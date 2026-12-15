# Troubleshooting and tests

| Symptom | Check |
| --- | --- |
| Demo stops before opening | Run check-config and verify the Python version, working directory and TOML path. |
| Local storage error | Ensure SQLite data and parent directories are writable by the service account and are on local storage. |
| Provider refuses startup | Check the authorized staging token and private group. Verify that another poller or webhook is not active. Avoid printing provider bodies or token-bearing URLs. |
| Older button expires | Use /status to resume the current draft, or /start to begin if it expired. Back and config updates invalidate earlier actions. |
| Accepted enquiry has no staff alert | Use status and review. Verify the reference in the authorized staff group before an operator decides an uncertain outcome. |
| Duplicates after database restore | Verify that only one worker is active and the restored snapshot did not requeue a delivered alert. |

~~~sh
python -m unittest discover -s tests -v
~~~

Tests use fictional data, temporary SQLite, and mocked transport. BOT_TEST_IMAGE enables a real smoke test against a built local image with network disabled. Keep diagnostic output private and remove identifiers and runtime file paths before sharing.
