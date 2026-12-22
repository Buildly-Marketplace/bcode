from hashlib import sha256
from types import SimpleNamespace
import threading

import pytest
from bb_code import workflows as wf, task_chats as tc
from bb_code.settings import load_settings
from bb_code.opencode_runner import git, snapshot, collect_diff
from bb_code.run_panel import get_run_panel


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv("BB_CODE_DATA_DIR",str(tmp_path/"prefs"))
    root=tmp_path/"project"
    root.mkdir()
    git(root,"init","-q")
    git(root,"config","user.email","review@example.test")
    git(root,"config","user.name","Reviewer")
    (root/".gitignore").write_text(".bb/\n")
    (root/"hello").write_text("original\n")
    git(root,"add",".")
    git(root,"commit","-qm","fixture")
    return root


def configure(root,mode="hybrid",review="commit",cloud="openai"):
    wf.configure(root,dict(root=str(root),mode=mode,review=review,cloud=cloud))
    return load_settings(root)


@pytest.mark.parametrize("mode,plan,agent",[("hybrid","openai","ollama"),("hosted","openai","openai"),("local","ollama","ollama")])
@pytest.mark.parametrize("review",wf.REVIEWS)
def test_modes(project,mode,plan,agent,review):
    settings=configure(project,mode,review)
    for action in ("chat","plan","hints","debug"):
        assert wf.route(project,settings,action).provider_for_mode(action)==plan
    assert wf.route(project,settings,"agent").provider==agent
    assert wf.read(project)["review"]==review
    assert not wf.read(project.parent)


def test_assignments(project):
    s=configure(project)
    assert wf.route(project,s,"agent","AI · Claude").provider=="anthropic"
    assert wf.route(project,s,"agent","AI · Grok").provider=="xai"
    assert wf.route(project,s,"agent","AI · OpenAI").model=="gpt-4.1"
    with pytest.raises(ValueError):
        wf.route(project,s,"agent","Human")
    local=configure(project,"local")
    with pytest.raises(ValueError):
        wf.route(project,local,"agent","AI · OpenAI")
    with pytest.raises(ValueError):
        wf.route(project,configure(project,"hosted"),"agent","AI · Alderaan")


def test_handoff(project):
    def send(action,**fields):
        return tc.tasks(project,dict(root=str(project),action=action,**fields))[0]
    a,b=[send("create",title=t,text=t)["id"] for t in ("Plan","Code")]
    fields=dict(owner="AI · Claude",feature="Feature 1",stage="Working")
    send("update",id=a,**fields)
    send("update",id=b,upstream=a,**fields)
    with pytest.raises(ValueError):
        tc.context(project,b)
    with pytest.raises(ValueError):
        send("update",id=a,upstream=b,**fields)
    send("update",id=a,**{**fields,"stage":"Accepted"})
    assert "Handoff from Plan" in tc.context(project,b)
    with pytest.raises(ValueError):
        send("update",id=b,upstream=a,**{**fields,"feature":"Other"})


@pytest.mark.parametrize("gate",wf.REVIEWS)
def test_gate(project,gate):
    configure(project,review=gate)
    original=git(project,"rev-parse","HEAD")
    store=get_run_panel(project/".bb/runs.json")
    runner=SimpleNamespace(store=store,lock=threading.RLock(),directory=project/".bb/agent-runs")
    key=store.start_run("change","opencode")["id"]
    tree=runner.directory/key/"worktree"
    base=snapshot(project,tree)
    (tree/"hello").write_text("feature\n")
    files,_=collect_diff(tree,base)
    patch=(tree.parent/"changes.patch").read_bytes()
    digest=sha256(patch).hexdigest()
    d=dict(repository=str(project),task="Edit hello",baseline=base,review=gate,patch_hash=digest)
    if gate=="pr":
        wf.prepare_branch(project,key,d,patch)
        d["proposal"]=wf.proposal(d,files,"tested")
    store.update_run(key,status="completed",details=d,files_changed=files)
    data=dict(root=str(project),id=key,digest=digest,decision="approved")
    with pytest.raises(ValueError):
        wf.review_run(project,runner,{**data,"digest":"different"})
    result=wf.review_run(project,runner,data)
    if gate=="code":
        assert not result["branch"]
    else:
        assert git(project,"show",result["branch"]+":hello")==b"feature\n"
    assert git(project,"rev-parse","HEAD")==original
    assert not git(project,"status","--porcelain")
    with pytest.raises(ValueError):
        wf.review_run(project,runner,data)
