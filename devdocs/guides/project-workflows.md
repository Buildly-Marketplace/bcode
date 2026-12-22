# Product workflows in Buildly Code

Choose **Project workflow** beside the provider selector. Routing and review apply to the current checkout. Link the folder to its Labs product in ProductLabs. Each checkout has its own preferences, even when two folders point to the same product.

| Workflow | Chat and planning | Agent defaults |
| --- | --- | --- |
| Hybrid | Selected hosted provider | Ollama |
| Hosted | Selected hosted provider | Selected hosted provider |
| Local | Ollama | Ollama |

Configure models and credentials in Providers first. Local controls model selection. Separately enabled MCP integrations can still use the network.

## Split a feature across providers

In **Tasks & chats**, give related tasks the same feature name. Leave the owner on Project workflow or assign a specific AI for the Agent step. For example, plan with OpenAI, implement with Alderaan and assign a review task to Claude if configured. Choose Hybrid when combining local and hosted models.

Move the first task to Human review or Accepted. Select it as the handoff for the next task and confirm sharing. The next model receives recent notes and results. Inspect them for private material before sharing with a hosted provider. Runs are sequential. Handoffs do not combine patches. Include the diff in the review context or start from a reviewed branch if the next task needs the changes.

## Review an agent run

Start from a clean Git commit. Commands still need permission. Review decisions apply to a single completed run. Keep a feature in one implementation run to review its complete diff together.

* **Code** asks before individual edits. Inspect the final patch in Runs.
* **Commit** lets edits accumulate in the isolated workspace. Approving the finished diff creates a commit on a local review branch.
* **Pull request** prepares a local branch and a proposed description after a successful run. Review both before publishing.

No review action pushes a branch, opens a remote pull request or merges it. Request changes and start another run if necessary.

## Hosted Labs on macOS

Quit other Buildly Code instances managing the folder before running the source build. From the bcode checkout with its development environment installed, run the following command. Replace the final argument with your project path.

```sh
BROWSER='open -b com.google.Chrome %s' \
BB_CODE_LABS_HOST=https://labs.buildly.io \
BB_CODE_OPENCODE_BIN='/Applications/Buildly Code.app/Contents/Resources/tools/opencode' \
.venv/bin/build --host 127.0.0.1 --port 18764 /absolute/project/path
```

Select the correct organization in Chrome before signing in through ProductLabs. Check the product ID against its portfolio link. The folder binding persists across restarts. Browser authorization is session based, so sign in again after restarting or when it expires.
