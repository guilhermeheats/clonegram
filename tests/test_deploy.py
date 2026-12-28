import os

from clonegram import config, deploy


def test_container_args_disk():
    args = deploy.container_args("docker", "disk")
    assert "CLONEGRAM_TMP_MODE=disk" in args
    assert "--tmpfs" in args
    assert args[args.index("--restart") + 1] == "on-failure:5"
    assert args[args.index("--stop-timeout") + 1] == "120"
    assert args[-2:] == ["clonegram:local", "worker"]


def test_container_args_podman_keep_id():
    args = deploy.container_args("podman", "auto")
    assert "--userns=keep-id" in args
    assert "CLONEGRAM_TMP_MODE=auto" in args


def test_env_file_does_not_override_container_runtime_env(tmp_path, monkeypatch):
    env_file = tmp_path / "env"
    env_file.write_text(
        "CLONEGRAM_DIR=/host/data\nCLONEGRAM_TMP_MODE=auto\n",
        encoding="utf-8",
    )
    monkeypatch.delenv(config.UNIT_ENV_MARKER, raising=False)
    monkeypatch.setenv("CLONEGRAM_DIR", "/data")
    monkeypatch.setenv("CLONEGRAM_TMP_MODE", "tmpfs")
    config.load_env_file(str(env_file))
    assert os.environ["CLONEGRAM_DIR"] == "/data"
    assert os.environ["CLONEGRAM_TMP_MODE"] == "tmpfs"


def test_modes_and_runtimes():
    assert {key for key, _ in deploy.MODES} == {"auto", "tmpfs", "disk"}
    assert {key for key, _ in deploy.RUNTIMES} == {
        "systemd",
        "docker",
        "podman",
        "lxc",
    }


def _wire(monkeypatch, tmp_path, running=True):
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.setattr(deploy.install, "REPO", str(tmp_path))
    monkeypatch.setattr(deploy, "_preflight", lambda: True)
    monkeypatch.setattr(deploy, "_container_exists", lambda runtime: False)
    monkeypatch.setattr(deploy.shutil, "which", lambda runtime: "/usr/bin/" + runtime)
    monkeypatch.setattr(deploy.service, "running", lambda: running)
    calls = {"stop": 0, "start": 0}
    monkeypatch.setattr(
        deploy.service,
        "stop",
        lambda: calls.__setitem__("stop", calls["stop"] + 1) or 0,
    )
    monkeypatch.setattr(
        deploy.service,
        "start",
        lambda: calls.__setitem__("start", calls["start"] + 1) or 0,
    )
    return calls


def test_deploy_container_requires_repo_dockerfile(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(deploy.install, "REPO", str(tmp_path))
    monkeypatch.setattr(deploy, "_preflight", lambda: True)
    monkeypatch.setattr(deploy.shutil, "which", lambda runtime: "/usr/bin/" + runtime)
    ran = []
    monkeypatch.setattr(deploy, "_run", lambda cmd, dry: ran.append(cmd) or 0)
    assert deploy.run(runtime="docker", tmp_mode="disk", yes=True) == 1
    assert "repository checkout" in capsys.readouterr().out
    assert ran == []


def test_deploy_build_failure_keeps_worker(tmp_path, monkeypatch):
    calls = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(deploy, "_run", lambda cmd, dry: 1)
    assert deploy.run(runtime="docker", tmp_mode="disk", yes=True) == 1
    assert calls == {"stop": 0, "start": 0}


def test_deploy_run_failure_restarts_worker(tmp_path, monkeypatch):
    calls = _wire(monkeypatch, tmp_path)

    def fake_run(cmd, dry):
        return 0 if cmd[1] == "build" else 1

    monkeypatch.setattr(deploy, "_run", fake_run)
    assert deploy.run(runtime="docker", tmp_mode="disk", yes=True) == 1
    assert calls == {"stop": 1, "start": 1}


def test_deploy_stop_failure_aborts(tmp_path, monkeypatch):
    calls = _wire(monkeypatch, tmp_path)
    monkeypatch.setattr(
        deploy.service, "stop", lambda: calls.__setitem__("stop", 1) or 1
    )
    ran = []
    monkeypatch.setattr(deploy, "_run", lambda cmd, dry: ran.append(cmd) or 0)
    assert deploy.run(runtime="docker", tmp_mode="disk", yes=True) == 1
    assert calls["stop"] == 1
    assert len(ran) == 1 and ran[0][1] == "build"


def test_deploy_confirmation_accepts_only_english_yes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(deploy.config, "load_env_file", lambda: None)
    answers = {
        "y": True,
        "yes": True,
        "Y": True,
        "YES": True,
        "n": False,
        "no": False,
        "N": False,
        "NO": False,
        "s": False,
        "sim": False,
        "não": False,
        "nao": False,
        "": False,
    }
    prompts = []
    current = [""]

    def fake_input(prompt):
        prompts.append(prompt)
        return current[0]

    monkeypatch.setattr("builtins.input", fake_input)
    for answer, accepted in answers.items():
        current[0] = answer
        calls = _wire(monkeypatch, tmp_path)
        ran = []
        monkeypatch.setattr(
            deploy, "_run", lambda cmd, dry, ran=ran: ran.append(cmd) or 0
        )
        assert deploy.run(runtime="docker", tmp_mode="disk", yes=False) == 0
        if accepted:
            assert calls == {"stop": 1, "start": 0}
            assert len(ran) == 2
        else:
            assert calls == {"stop": 0, "start": 0}
            assert len(ran) == 1
        capsys.readouterr()
    assert prompts
    assert all(prompt.endswith("[y/N] ") for prompt in prompts)
