Extra Mosquitto settings go here as `*.conf` files (loaded by `include_dir` in `../mosquitto.conf`).

`*.conf` files in this folder are not tracked in git because they can hold passwords.
Example: `scripts/set_bridge.sh` creates `bridge-legacy.conf` (test bridge from the old broker).
This README keeps the folder in git, because Mosquitto needs the folder to exist.
