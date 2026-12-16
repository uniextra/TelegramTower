import logging
from unittest.mock import MagicMock
import pytest
from docker.errors import APIError

from docker_manager import DockerManager


@pytest.fixture
def mock_docker_client(mocker):
    mock_client = MagicMock()
    mocker.patch("docker.from_env", return_value=mock_client)
    return mock_client


def test_get_containers(mock_docker_client):
    manager = DockerManager()
    manager.client.containers.list.return_value = ["container1", "container2"]

    containers = manager.get_containers()
    assert len(containers) == 2
    manager.client.containers.list.assert_called_once()


def test_check_for_updates_no_tags(mock_docker_client):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.attrs = {"Config": {"Image": ""}}
    mock_container.image.tags = []
    mock_container.image.attrs = {}

    assert manager.check_for_updates(mock_container) == (None, None, None, False)


def test_check_for_updates_update_available(mock_docker_client, mocker):
    manager = DockerManager()

    mock_container = MagicMock()
    mock_container.attrs = {"Config": {"Image": "myimage:latest"}}
    mock_container.image.tags = ["myimage:latest"]
    mock_container.image.attrs = {"RepoDigests": ["myimage@sha256:oldhash"]}

    mock_registry_data = MagicMock()
    mock_registry_data.id = "sha256:newhash"
    manager.client.images.get_registry_data.return_value = mock_registry_data

    mocker.patch(
        "registry_api.RegistryFetcher.get_remote_image_info",
        return_value={
            "created": "2026-08-19T04:32:10Z",
            "version": "1.4",
            "source": "https://github.com/a",
        },
    )

    result = manager.check_for_updates(mock_container)
    assert result == (
        "myimage:latest",
        "sha256:newhash",
        {
            "created": "2026-08-19T04:32:10Z",
            "version": "1.4",
            "source": "https://github.com/a",
        },
        False,
    )


def test_check_for_updates_no_update(mock_docker_client):
    manager = DockerManager()

    mock_container = MagicMock()
    mock_container.attrs = {"Config": {"Image": "myimage:latest"}}
    mock_container.image.tags = ["myimage:latest"]
    mock_container.image.attrs = {"RepoDigests": ["myimage@sha256:samehash"]}

    mock_registry_data = MagicMock()
    mock_registry_data.id = "sha256:samehash"
    manager.client.images.get_registry_data.return_value = mock_registry_data

    result = manager.check_for_updates(mock_container)
    assert result == (None, None, None, False)


def test_check_for_updates_403_logs_warning(mock_docker_client, caplog):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.name = "soulsync-webui"
    mock_container.attrs = {"Config": {"Image": "soulsync/webui:latest"}}

    mock_response = MagicMock()
    mock_response.status_code = 403
    manager.client.images.get_registry_data.side_effect = APIError(
        "Forbidden", response=mock_response
    )

    with caplog.at_level(logging.WARNING):
        result = manager.check_for_updates(mock_container)

    assert result == (None, None, None, False)
    assert "DISTRIBUTION=1" in caplog.text
    assert "403" in caplog.text


def test_check_for_updates_missing_repo_digests_logs_warning(mock_docker_client, caplog):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.name = "local_app"
    mock_container.attrs = {"Config": {"Image": "local_app:latest"}}
    mock_container.image.attrs = {"RepoDigests": []}

    mock_registry_data = MagicMock()
    mock_registry_data.id = "sha256:remotehash"
    manager.client.images.get_registry_data.return_value = mock_registry_data

    with caplog.at_level(logging.WARNING):
        result = manager.check_for_updates(mock_container)

    assert result == (None, None, None, False)
    assert "no RepoDigests" in caplog.text


def test_check_for_updates_same_version(mock_docker_client, mocker):
    manager = DockerManager()

    mock_container = MagicMock()
    mock_container.attrs = {
        "Config": {
            "Image": "myimage:latest",
            "Labels": {"org.opencontainers.image.version": "1.4.0"},
        }
    }
    mock_container.image.tags = ["myimage:latest"]
    mock_container.image.attrs = {
        "RepoDigests": ["myimage@sha256:oldhash"],
        "Config": {"Labels": {"org.opencontainers.image.version": "1.4.0"}},
    }
    mock_registry_data = MagicMock()
    mock_registry_data.id = "sha256:newhash"
    manager.client.images.get_registry_data.return_value = mock_registry_data

    mocker.patch(
        "registry_api.RegistryFetcher.get_remote_image_info",
        return_value={
            "created": "2026-08-19T04:32:10Z",
            "version": "1.4.0",
            "labels": {"org.opencontainers.image.version": "1.4.0"},
            "config": {"Labels": {"org.opencontainers.image.version": "1.4.0"}},
        },
    )

    image_name, remote_digest, remote_info, is_same_version = manager.check_for_updates(mock_container)
    assert is_same_version is True


def test_update_container_self_update_blocked(mock_docker_client):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.name = "telegramtower"
    mock_container.attrs = {"Config": {"Image": "uniextra/telegramtower:latest"}}
    manager.client.containers.get.return_value = mock_container

    success, msg_key, details = manager.update_container("self_id")
    assert success is False
    assert msg_key == "self_update_blocked"


def test_update_container_socket_proxy_blocked(mock_docker_client):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.name = "docker-socket-proxy"
    mock_container.attrs = {"Config": {"Image": "tecnativa/docker-socket-proxy:latest"}}
    manager.client.containers.get.return_value = mock_container

    success, msg_key, details = manager.update_container("proxy_id")
    assert success is False
    assert msg_key == "socket_proxy_blocked"


def test_update_container_preserves_security_attributes(mock_docker_client, mocker):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.id = "mock_container_secure_123"
    mock_container.name = "secure_app"
    mock_container.status = "stopped"
    mock_container.attrs = {
        "Config": {
            "Image": "secure_app:latest",
            "Cmd": ["run"],
            "Env": ["ENV=1"],
            "Labels": {"app": "test"},
            "WorkingDir": "/app",
            "User": "1000:1000",
            "Healthcheck": {"Test": ["CMD", "curl", "-f", "http://localhost"]},
        },
        "HostConfig": {
            "Binds": ["/host/data:/data:ro"],
            "PortBindings": {"80/tcp": [{"HostPort": "8080"}]},
            "NetworkMode": "bridge",
            "RestartPolicy": {"Name": "unless-stopped"},
            "SecurityOpt": ["no-new-privileges:true"],
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "Tmpfs": {"/tmp": ""},
            "Ulimits": [{"Name": "nofile", "Soft": 1024, "Hard": 2048}],
            "Sysctls": {"net.core.somaxconn": "1024"},
        },
        "Mounts": [],
        "NetworkSettings": {"Networks": {}},
    }
    mock_container.image.id = "sha256:old"
    manager.client.containers.get.return_value = mock_container

    new_img = MagicMock()
    new_img.id = "sha256:new"
    new_img.attrs = {"Config": {"Labels": {}}}
    manager.client.images.pull.return_value = new_img

    recreated = MagicMock()
    recreated.name = "secure_app"
    manager.client.containers.create.return_value = recreated

    success, msg_key, details = manager.update_container("secure_id")
    assert success is True
    assert msg_key == "update_success"

    # Verify that create was called with preserved security options
    manager.client.containers.create.assert_called_once()
    create_kwargs = manager.client.containers.create.call_args[1]
    assert create_kwargs["security_opt"] == ["no-new-privileges:true"]
    assert create_kwargs["read_only"] is True
    assert create_kwargs["cap_drop"] == ["ALL"]
    assert create_kwargs["tmpfs"] == {"/tmp": ""}
    assert create_kwargs["working_dir"] == "/app"
    assert create_kwargs["user"] == "1000:1000"
    assert create_kwargs["healthcheck"] == {"Test": ["CMD", "curl", "-f", "http://localhost"]}


def test_update_container_rollback_on_failure(mock_docker_client):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.id = "mock_container_rollback_123"
    mock_container.name = "my_app"
    mock_container.status = "running"
    mock_container.attrs = {
        "Config": {"Image": "my_app:latest", "Cmd": None, "Env": None, "Labels": {}},
        "HostConfig": {"Binds": None, "PortBindings": None, "NetworkMode": "bridge", "RestartPolicy": {}},
        "NetworkSettings": {"Networks": {}},
    }
    mock_container.image.id = "sha256:old"
    manager.client.containers.get.return_value = mock_container

    new_img = MagicMock()
    new_img.id = "sha256:new"
    manager.client.images.pull.return_value = new_img

    # Simulate run failing
    from docker.errors import APIError
    manager.client.containers.run.side_effect = APIError("Port conflict")

    success, msg_key, details = manager.update_container("c_id")

    assert success is False
    assert msg_key == "err_recreate"
    mock_container.rename.assert_any_call("my_app_tt_backup")
    mock_container.rename.assert_any_call("my_app")
    mock_container.start.assert_called_once()


def test_extract_bind_targets_parses_modes_and_normalizes():
    assert DockerManager._extract_bind_targets(None) == set()
    assert DockerManager._extract_bind_targets([]) == set()

    binds = [
        "v4_soulsync_database:/app/data",
        "abc123def456:/app/MusicVideos:ro",
        "/host/cfg:/config:rw,z",
        "myvol:/app/trailing/",
        r"C:\host\dir:/app/win:ro",
    ]
    assert DockerManager._extract_bind_targets(binds) == {
        "/app/data",
        "/app/MusicVideos",
        "/config",
        "/app/trailing",
        "/app/win",
    }


def test_recreate_container_skips_duplicate_mounts_from_binds(mock_docker_client, mocker):
    mocker.patch("time.sleep")
    manager = DockerManager()

    binds = [
        "v4_soulsync_database:/app/data",
        "abc123def456:/app/MusicVideos:ro",
        "/host/cfg:/config:rw,z",
    ]
    mock_container = MagicMock()
    mock_container.id = "mock_container_mounts_123"
    mock_container.name = "soulsync-webui"
    mock_container.status = "running"
    mock_container.attrs = {
        "Config": {"Image": "soulsync:latest", "Cmd": None, "Env": None, "Labels": {}},
        "HostConfig": {
            "Binds": binds,
            "PortBindings": None,
            "NetworkMode": "bridge",
            "RestartPolicy": {},
        },
        "Mounts": [
            {"Type": "volume", "Name": "v4_soulsync_database", "Destination": "/app/data", "RW": True},
            {"Type": "volume", "Name": "abc123def456", "Destination": "/app/MusicVideos/", "RW": False},
            {"Type": "bind", "Source": "/host/cfg", "Destination": "/config", "RW": True},
            {"Type": "volume", "Name": "extra_named_vol", "Destination": "/app/extra", "RW": True},
        ],
        "NetworkSettings": {"Networks": {}},
    }
    mock_container.image.id = "sha256:old"
    manager.client.containers.get.return_value = mock_container

    new_img = MagicMock()
    new_img.id = "sha256:new"
    new_img.attrs = {"Config": {"Labels": {}}}
    manager.client.images.pull.return_value = new_img

    recreated = MagicMock()
    recreated.id = "new_id"
    recreated.name = "soulsync-webui"
    recreated.status = "running"
    manager.client.containers.run.return_value = recreated

    success, msg_key, _ = manager.update_container("mock_container_mounts_123")
    assert success is True
    assert msg_key == "update_success"

    manager.client.containers.run.assert_called_once()
    run_kwargs = manager.client.containers.run.call_args[1]
    assert run_kwargs["volumes"] == binds
    assert len(run_kwargs["mounts"]) == 1
    assert run_kwargs["mounts"][0]["Target"] == "/app/extra"
    assert run_kwargs["mounts"][0]["Source"] == "extra_named_vol"


def test_recreate_container_omits_mounts_when_all_covered_by_binds(mock_docker_client):
    manager = DockerManager()
    binds = ["dockhand_data:/app/data"]
    mock_container = MagicMock()
    mock_container.id = "mock_container_dockhand"
    mock_container.name = "dockhand"
    mock_container.status = "stopped"
    mock_container.attrs = {
        "Config": {"Image": "dockhand:latest", "Cmd": None, "Env": None, "Labels": {}},
        "HostConfig": {
            "Binds": binds,
            "PortBindings": None,
            "NetworkMode": "bridge",
            "RestartPolicy": {},
        },
        "Mounts": [
            {"Type": "volume", "Name": "dockhand_data", "Destination": "/app/data", "RW": True},
        ],
        "NetworkSettings": {"Networks": {}},
    }
    mock_container.image.id = "sha256:old"
    manager.client.containers.get.return_value = mock_container

    new_img = MagicMock()
    new_img.id = "sha256:new"
    new_img.attrs = {"Config": {"Labels": {}}}
    manager.client.images.pull.return_value = new_img

    recreated = MagicMock()
    recreated.id = "new_dockhand"
    recreated.name = "dockhand"
    manager.client.containers.create.return_value = recreated

    success, msg_key, _ = manager.update_container("mock_container_dockhand")
    assert success is True
    assert msg_key == "update_success"

    create_kwargs = manager.client.containers.create.call_args[1]
    assert create_kwargs["volumes"] == binds
    assert "mounts" not in create_kwargs


def test_recreate_container_preserves_mounts_when_binds_is_none(mock_docker_client):
    manager = DockerManager()
    mock_container = MagicMock()
    mock_container.id = "mock_container_none_binds"
    mock_container.name = "only_mounts_app"
    mock_container.status = "stopped"
    mock_container.attrs = {
        "Config": {"Image": "app:latest", "Cmd": None, "Env": None, "Labels": {}},
        "HostConfig": {
            "Binds": None,
            "PortBindings": None,
            "NetworkMode": "bridge",
            "RestartPolicy": {},
        },
        "Mounts": [
            {"Type": "volume", "Name": "app_vol", "Destination": "/app/data", "RW": False},
        ],
        "NetworkSettings": {"Networks": {}},
    }
    mock_container.image.id = "sha256:old"
    manager.client.containers.get.return_value = mock_container

    new_img = MagicMock()
    new_img.id = "sha256:new"
    new_img.attrs = {"Config": {"Labels": {}}}
    manager.client.images.pull.return_value = new_img

    recreated = MagicMock()
    recreated.id = "new_only_mounts"
    recreated.name = "only_mounts_app"
    manager.client.containers.create.return_value = recreated

    success, msg_key, _ = manager.update_container("mock_container_none_binds")
    assert success is True
    assert msg_key == "update_success"

    create_kwargs = manager.client.containers.create.call_args[1]
    assert create_kwargs["volumes"] is None
    assert len(create_kwargs["mounts"]) == 1
    assert create_kwargs["mounts"][0]["Target"] == "/app/data"
    assert create_kwargs["mounts"][0]["Source"] == "app_vol"
    assert create_kwargs["mounts"][0]["ReadOnly"] is True
