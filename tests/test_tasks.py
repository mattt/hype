import threading
import time
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import hype
from hype import create_fastapi_app


@pytest.fixture
def release() -> Iterator[threading.Event]:
    event = threading.Event()
    yield event
    event.set()


@pytest.fixture
def client(release: threading.Event) -> Iterator[TestClient]:
    @hype.up
    def block(fail: bool = False) -> str:
        release.wait(timeout=10)
        if fail:
            raise ValueError("failed")
        return "done"

    app = create_fastapi_app([block])
    with TestClient(app) as client:
        yield client
        release.set()


def start_task(client: TestClient, fail: bool = False) -> str:
    response = client.post("/block", json={"fail": fail}, headers={"Prefer": "wait=1"})
    assert response.status_code == 202
    return response.headers["Location"]


def wait_until_not_found(client: TestClient, location: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if client.get(location).status_code == 404:
            return
        time.sleep(0.01)
    pytest.fail(f"{location} still exists")


def assert_not_found(response) -> None:
    assert response.status_code == 404
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json() == {"status": 404, "detail": "Task not found"}


def test_get_running_task(client: TestClient):
    location = start_task(client)
    id = location.removeprefix("/tasks/")

    response = client.get(location)
    assert response.status_code == 200
    assert response.json() == {"id": id, "status": "running"}


def test_cancel_running_task(client: TestClient):
    location = start_task(client)
    id = location.removeprefix("/tasks/")

    response = client.post(f"{location}/cancel")
    assert response.status_code == 202
    assert response.json() == {"id": id, "status": "cancelling"}

    wait_until_not_found(client, location)
    assert_not_found(client.get(location))
    assert_not_found(client.post(f"{location}/cancel"))


@pytest.mark.parametrize("fail", [False, True], ids=["finished", "failed"])
def test_done_task(client: TestClient, release: threading.Event, fail: bool):
    location = start_task(client, fail=fail)
    release.set()

    wait_until_not_found(client, location)
    assert_not_found(client.get(location))
    assert_not_found(client.post(f"{location}/cancel"))


@pytest.mark.parametrize(
    "id", [str(uuid4()), "not-a-uuid"], ids=["unknown", "malformed"]
)
def test_unknown_task(client: TestClient, id: str):
    assert_not_found(client.get(f"/tasks/{id}"))
    assert_not_found(client.post(f"/tasks/{id}/cancel"))
