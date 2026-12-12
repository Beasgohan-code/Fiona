# Dependency inputs and locks

`merged.txt` is the human-maintained list of direct runtime requirements. The
universal, hash-locked `merged.lock.txt` pins every resolved Python package;
`requirements.txt` includes that lock for local deployments and the Docker
image. Docker, the CI deployment-import rehearsal, and `pip-audit` install or
audit the lock rather than resolving the input list independently. `pip` itself
is pinned in the runtime input so the installer version is reproducible too.

`test.txt` lists the two direct third-party packages required by the complete
unit-test suite: PyYAML (locale/plugin manifest tests) and Pillow (player-card
rendering tests). CI installs `test.lock.txt` with `--require-hashes`; without
these dependencies, manifest tests fail to import and Pillow tests are skipped.

`ci.txt` pins Ruff, Bandit, and pip-audit; the lint and security jobs install
`ci.lock.txt`, including hashes for their transitive dependencies.

Regenerate locks after reviewing direct-input changes, using the supported
Python floor (the current lockfiles were generated with uv 0.13.14):

```sh
uv pip compile requirements/merged.txt \
  --generate-hashes --universal --python-version 3.11.5 \
  --output-file requirements/merged.lock.txt
uv pip compile requirements/test.txt \
  --generate-hashes --universal --python-version 3.11.5 \
  --output-file requirements/test.lock.txt
uv pip compile requirements/ci.txt \
  --generate-hashes --universal --python-version 3.11.5 \
  --output-file requirements/ci.lock.txt
```

Review package/version/hash changes in all lock diffs; do not hand-edit the
lockfiles. The locks cover Python package artifacts, not the rolling Docker
base image, operating-system packages installed by `apt`, or the explicitly
opt-in third-party plugin repository.
