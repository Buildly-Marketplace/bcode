"""Project-local coordination. Never infer permission to push or merge."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from . import providers
from .settings import WORK_MODES, load_settings, save_settings

LOCK = threading.RLock()
ASSIGNEES = {"AI · Alderaan": "ollama", "AI · OpenAI": "openai",
             "AI · Claude": "anthropic", "AI · Grok": "xai",
             "AI · Compatible": "openai-compatible"}
HOSTED = {"openai", "anthropic", "xai", "openai-compatible"}
REVIEWS = ("code", "commit", "pr")


def path(root):
    # Approval preferences cannot be supplied by a cloned repository.
    key = sha256(os.fsencode(root.resolve())).hexdigest()
    return providers.data_directory() / "workflows" / (key + ".json")


def read(root):
    try:
        return json.loads(path(root).read_text())
    except FileNotFoundError:
        return {}


def configure(root, data):
    if data.get("root") != str(root.resolve()):
        raise ValueError("Project changed. Reopen workflow settings.")
    mode, review = data.get("mode"), data.get("review")
    cloud = data.get("cloud", "openai")
    if mode not in ("hybrid", "hosted", "local") or review not in REVIEWS or cloud not in HOSTED:
        raise ValueError("Select a workflow, provider and review point.")
    with LOCK:
        current = load_settings(root)
        local = current.provider_config("ollama")
        if mode != "hosted" and not local.base_url.startswith(("http://", "https://")):
            raise ValueError("Configure Ollama first.")
        profiles = providers.profiles()
        overrides = dict(current.providers)
        for name in ("ollama", cloud):
            conf = current.provider_config(name)
            model = overrides.get(name, {}).get("model") or (
                current.model if current.provider == name else profiles.get(name, {}).get("model")
            ) or conf.model
            if name == "openai-compatible" and mode != "local" and not conf.base_url:
                raise ValueError("Set up the compatible endpoint first.")
            overrides[name] = {**overrides.get(name, {}), "model": model}
            if name == "ollama":
                overrides[name]["base_url"] = current.ollama_url
            elif name == "openai-compatible":
                overrides[name].update(base_url=conf.base_url, api_key_env_var=conf.api_key_env_var)
        primary = "ollama" if mode == "local" else cloud
        routes = {m: primary for m in WORK_MODES}
        if mode == "hybrid":
            routes["agent"] = "ollama"
        profile = overrides[primary]
        updated = replace(current, provider=primary, model=profile["model"], providers=overrides,
                          api_base_url=profile.get("base_url", "") if primary == "openai-compatible" else "",
                          api_key_env_var=profile.get("api_key_env_var", providers.PROVIDERS.get(primary, {}).get("env", "")),
                          mode_providers=routes, agent_mode="single")
        policy = dict(mode=mode, review=review, cloud=cloud)
        target = path(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", delete=False) as f:
            json.dump(policy, f)
        save_settings(root, updated)
        os.replace(f.name, target)
        return policy


def route(root, settings, mode, owner=None):
    policy = read(root)
    provider = settings.provider_for_mode(mode)
    if policy:
        provider = policy["cloud"]
        if policy["mode"] == "local" or (policy["mode"] == "hybrid" and mode == "agent"):
            provider = "ollama"
    if mode == "agent" and owner:
        if owner in ("Human", "Other"):
            raise ValueError("Assign this task to an AI before starting an agent.")
        provider = ASSIGNEES.get(owner, provider)
        if policy.get("mode") == "local" and provider != "ollama":
            raise ValueError("This project is local only. Reassign the task or switch workflows.")
        if policy.get("mode") == "hosted" and provider == "ollama":
            raise ValueError("This project is hosted only. Reassign the task or switch workflows.")
    if not policy and not owner and mode not in settings.mode_providers:
        return settings
    overrides = dict(settings.providers)
    if owner in ASSIGNEES and provider != settings.provider and provider not in overrides:
        model = providers.profiles().get(provider, {}).get("model")
        if model:
            overrides[provider] = {"model": model}
    updated = replace(settings, providers=overrides,
                      mode_providers={**settings.mode_providers, mode: provider})
    config = updated.provider_config_for_mode(mode)
    if owner == "AI · Alderaan":
        from urllib.parse import urlparse
        if urlparse(config.base_url).hostname != "alderaan.home":
            raise ValueError("Select Alderaan as Agent provider before sending this task")
    if mode != "agent":
        return updated
    return replace(updated, provider=provider, model=config.model,
                   api_base_url=config.base_url if provider != "ollama" else "",
                   ollama_url=config.base_url if provider == "ollama" else settings.ollama_url,
                   api_key_env_var=config.api_key_env_var)


def review_run(root, runner, data):
    """Record decisions against the actual patch. Never mutate the user's index."""
    from .opencode_runner import git
    key = data.get("id", "")
    if data.get("root") != str(root.resolve()) or not re.fullmatch(r"[\w-]+", key):
        raise ValueError("Invalid project or run")
    with runner.lock:
        run = runner.store.get_run(key)
        if not run or run["status"] != "completed" or not run["files_changed"]:
            raise ValueError("Only completed changes can advance")
        d = run["details"]
        if d.get("repository") != str(root) or d.get("decision"):
            raise ValueError("Wrong project or review already recorded")
        patch = (runner.directory / key / "changes.patch").read_bytes()
        digest = sha256(patch).hexdigest()
        if digest != d.get("patch_hash") or digest != data.get("digest"):
            raise ValueError("Patch changed. Review a fresh run.")
        decision = data.get("decision")
        if decision not in ("approved", "changes requested"):
            raise ValueError("Invalid decision")
        level = d["review"]
        if decision == "approved" and level == "commit":
            prepare_branch(root, key, d, patch)
        if decision == "approved" and level == "pr" and not d.get("proposal"):
            raise ValueError("Missing review branch. Start a fresh run from a clean base.")
        d.update(decision=decision)
        runner.store.update_run(key, details=d)
        return {"decision":decision, "branch":d.get("branch")}


def prepare_branch(root, key, details, patch):
    """Use the clean source commit as parent. Never publish the input snapshot."""
    from .opencode_runner import git
    baseline = details["baseline"]
    parent = git(root, "rev-parse", baseline + "^").decode().strip()
    if git(root, "rev-parse", "HEAD").decode().strip() != parent or git(
        root, "diff", "--name-only", parent, baseline
    ):
        raise ValueError("Start from a clean, unchanged base before creating a review branch.")
    if sha256(patch).hexdigest() != details["patch_hash"]:
        raise ValueError("Run patch has changed.")
    with tempfile.TemporaryDirectory() as temp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(temp) / "index"))
        git(root, "read-tree", parent, env=env)
        git(root, "apply", "--cached", "--binary", "-", input=patch, env=env)
        tree = git(root, "write-tree", env=env).decode().strip()
        message = details["task"].splitlines()[0][:100]
        commit = git(root, "commit-tree", tree, "-p", parent, input=message.encode(), env=env).decode().strip()
        branch = "codex/review-" + key
        git(root, "branch", branch, commit)
        details.update(branch=branch, commit=commit)


def proposal(details, files, result):
    return "\n\n".join(["## " + details["task"].splitlines()[0][:100],
                        result, "## Files", "\n".join("- " + f for f in files),
                        "## Verification", details.get("verification", "Check tests manually.")])
