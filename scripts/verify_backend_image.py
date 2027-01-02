"""Build-independent smoke test for the packaged API on an isolated Docker network.

Usage: python scripts/verify_backend_image.py <local-image-tag>
Only temporary containers and their test data are removed. No host ports are used.
"""
import secrets
import subprocess
import sys
import time
from urllib.parse import urlunsplit
from uuid import uuid4


def docker(*args: str, capture=False):
    result = subprocess.run(["docker", *args], text=True,
                            stdout=subprocess.PIPE if capture else None)
    if result.returncode:
        # Full command lines include the disposable database credentials.
        raise RuntimeError(f"Docker {args[0]} failed with exit code {result.returncode}")
    return result.stdout


def verify(image: str):
    if image.startswith("-"):
        raise ValueError("Expected a local image tag")
    docker("image", "inspect", image, capture=True)
    name = f"predictiq-check-{uuid4().hex[:12]}"
    database = name + "-pg"
    password = secrets.token_hex(16)
    dsn = urlunsplit(("postgresql", f"postgres:{password}@{database}", "/predictiq_test", "", ""))
    env = ["-e", "APP_ENV=test", "-e", "GCLOUD_PROJECT=demo-predictiq",
           "-e", "FIREBASE_AUTH_EMULATOR_HOST=firebase:9099",
           "-e", f"DATABASE_URL={dsn}",
           "-e", "OPENBLAS_NUM_THREADS=1", "-e", "OMP_NUM_THREADS=1"]
    started = []
    docker("network", "create", "--internal", name)
    try:
        docker("run", "-d", "--network", name, "--name", database, "-e", "POSTGRES_DB=predictiq_test",
               "-e", f"POSTGRES_PASSWORD={password}", "postgres:16-bookworm")
        started.append(database)
        for _ in range(90):
            if subprocess.run(["docker", "exec", database, "pg_isready", "-q", "-h", "127.0.0.1",
                               "-U", "postgres", "-d", "predictiq_test"]).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Database startup timed out")
        for target in ("upgrade head", "downgrade 007_estimate_actuals", "upgrade head"):
            docker("run", "--rm", "--network", name, *env, image, "python", "-m", "alembic", *target.split())
        docker("run", "-d", "--network", name, "--name", name, *env, image)
        started.append(name)
        for _ in range(90):
            status = docker("inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}",
                            name, capture=True).strip()
            if status == "running healthy":
                break
            if not status.startswith("running "):
                raise RuntimeError(f"API exited with state {status}")
            time.sleep(2)
        else:
            raise RuntimeError("Docker readiness timed out")
        docker("exec", name, "python", "-c", """
import os, json, urllib.request, tempfile
assert os.getuid() != 0
with tempfile.TemporaryFile(dir='./uploads') as file:
    file.write(b'smoke')
def get(path):
    with urllib.request.urlopen('http://localhost:8000'+path, timeout=10) as response:
        return json.load(response)
assert get('/api/v1/live')['status'] == 'alive'
ready = get('/api/v1/ready')
assert ready['services']['database'] == 'connected'
assert ready['services']['ml_model'] == 'ready'
spec = get('/openapi.json')
print('Validated packaged API', ready['version'], 'operations',
      sum(len(methods) for methods in spec['paths'].values()))
""")
    finally:
        for container in reversed(started):
            docker("rm", "-fv", container)
        docker("network", "rm", name)


if __name__ == "__main__":
    verify(sys.argv[1])
