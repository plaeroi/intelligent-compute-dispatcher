# intelligent-compute-dispatcher v0.1.0rc1

Release candidate for local use. Schedule trusted local workloads with resource admission, persistent job state, retries and cancellation.

## Try the release

Use Python 3.14 in an activated virtual environment. Start at the root of a fresh source checkout. The commands below target the core example. See the README for additional interfaces and platform requirements.

~~~shell
python -m pip install -e ".[dev,api,metrics]"
icd submit examples/primes.json --wait
~~~

## Verification

292 passed and one Windows symlink case skipped. Five Studio tests passed. These results come from local Windows verification. They exclude hosted CI for this release. No physical validation or security certification is claimed.

## Operating limits and security

Plugins run trusted code. Admission accounting does not enforce OS quotas. Keep the authenticated API local. Follow the private reporting guidance in SECURITY.md. Remove credentials, local paths and proprietary inputs from reproductions.

## Further work

Check recovery on more host and worker configurations.
