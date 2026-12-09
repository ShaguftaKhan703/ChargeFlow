"""Load a local image into every Docker Desktop kind node (standard library).

Stream archive bytes directly to ctr: Docker Desktop node filesystems are not
always exposed through `docker cp`, and PowerShell text pipelines corrupt tar.
"""

import argparse
import json
import subprocess
import tempfile


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="chargeflow-frontend:v1")
    image = parser.parse_args().image
    nodes = json.loads(run(
        "kubectl", "--context", "docker-desktop", "get", "nodes", "-o", "json",
        capture_output=True, text=True,
    ).stdout)["items"]
    names = [node["metadata"]["name"] for node in nodes]
    if not names:
        raise SystemExit("Docker Desktop has no Kubernetes nodes.")
    for name in names:
        run("docker", "container", "inspect", "--format", "{{.Name}}", name, capture_output=True)

    # TemporaryFile and subprocess file descriptors preserve binary bytes on
    # Windows and remove the temporary archive when the context exits.
    with tempfile.TemporaryFile(suffix=".tar") as archive:
        run("docker", "image", "save", image, stdout=archive)
        for name in names:
            archive.seek(0)
            run("docker", "exec", "-i", name, "ctr", "--namespace", "k8s.io", "images", "import", "-", stdin=archive)
            images = run("docker", "exec", name, "ctr", "--namespace", "k8s.io", "images", "ls", "--quiet", capture_output=True, text=True).stdout.splitlines()
            canonical = f"docker.io/library/{image}" if "/" not in image else image
            if canonical not in images:
                raise SystemExit(f"Imported image {canonical} was not found on {name}.")
            print(f"Verified {canonical} in {name}'s Kubernetes image store.", flush=True)


if __name__ == "__main__":
    main()
