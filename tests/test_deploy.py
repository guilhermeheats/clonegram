from tgclone import deploy


def test_container_args_disk():
    args = deploy.container_args("docker", "disk")
    assert "TGCLONE_TMP_MODE=disk" in args
    assert "--tmpfs" in args
    assert args[-2:] == ["tgclone:local", "worker"]


def test_container_args_podman_keep_id():
    args = deploy.container_args("podman", "auto")
    assert "--userns=keep-id" in args
    assert "TGCLONE_TMP_MODE=auto" in args


def test_modes_and_runtimes():
    assert {key for key, _ in deploy.MODES} == {"auto", "tmpfs", "disk"}
    assert {key for key, _ in deploy.RUNTIMES} == {
        "systemd",
        "docker",
        "podman",
        "lxc",
    }
