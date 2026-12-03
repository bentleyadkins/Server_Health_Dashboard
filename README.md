# Server Health Dashboard

UTC Senior Capstone Project - A dashboard application that monitors the health meterics of servers using XAMPP, Docker, and Python FastAPI package.

## Prerequistes

1. Install Docker Desktop to run the application and its MySQL database with Docker Compose. XAMPP is only needed if you want to run MySQL outside Docker.

[XAMPP Download](https://www.apachefriends.org/download.html)

2. Download Docker Desktop for your machine to host the Docker containers.

[Docker (Windows Download)](https://docs.docker.com/desktop/setup/install/windows-install/)

[Docker (Linux Download)](https://docs.docker.com/desktop/setup/install/linux/)

## Quickstart/Docker Build

From the project directory, build and start the application and MySQL database:

```powershell
docker compose up --build -d
```

Check that both services are running, then open the dashboard:

```powershell
docker compose ps
```

```text
http://localhost:8000/
```

To follow application logs, run `docker compose logs -f app` and press Ctrl+C
when finished. To stop the containers, run `docker compose down`.

## Development, Testing, Debugging

### Windows Setup (Command Prompt)

1. Install python 3.12.10
```
py install 3.12.10
```

2. Create the .venv
```
py -3.12 -m venv .venv
```

3. Activate .venv
```
.venv\Scripts\activate
```

4. Run requirements.txt for packages
```
pip install -r requirements.txt
```

5. Start the FastAPI application in reload so FastAPI changes happen immediately
```
py -m uvicorn main:app --reload
```

6. Navigate to a browser and open the FastAPI. NOTE -> Ensure 127.0.0.1 is the host connection for the database when debugging
```
http://127.0.0.1:8000/
```

### Local and Remote Server Health Collection

The dashboard uses `psutil` to collect CPU, RAM, and root-disk usage for this
machine when a registered hostname resolves to the machine running FastAPI.
Add it from the dashboard as `localhost`, its computer name, or one of its
local IP addresses. The SSH port is ignored for local collection, and no SSH
environment variables are required when monitoring only this machine.

Other registered Linux servers are monitored over SSH. Before starting
FastAPI, configure the SSH username and, when needed, the private-key path in
the same shell. The configured SSH username is used for every remote server:

```powershell
$env:SSH_USER = "seed"
$env:SSH_KEY_FILE = "$HOME\.ssh\id_ed25519"
$env:HEALTH_POLL_INTERVAL = "3"
py -m uvicorn main:app --reload
```

Health collection and dashboard refresh both default to every 3 seconds. Set
`HEALTH_POLL_INTERVAL` to another number of seconds before starting the app to
change both intervals. A collection that takes longer than the interval starts
the next collection as soon as the current one finishes.

`SSH_KEY_FILE` is optional when SSH agent or default-key authentication is
available. Paramiko verifies host keys using the app user's SSH `known_hosts`
file; add each remote server's host key before collection. Register servers
from the dashboard using their reachable hostname/IP and SSH port. A newly
registered server shows unavailable metrics until its first successful sample.
The dashboard marks readings older than two minutes offline.

When running the app in Docker, the container must be able to reach the remote
servers and access the SSH key and `known_hosts` file securely. Do not copy
private keys into the image. Local metrics collected in Docker describe the
container environment, not necessarily the physical host.

The dashboard's Admin view lets you change CPU, RAM, and disk alert thresholds,
configure a notification email address, and view a server's recent metric
history. Thresholds and the notification address are held in memory and reset
when the app restarts. Email delivery is not configured; saving an address does
not send email.

All dashboard and history timestamps are displayed in fixed Eastern Standard
Time (EST, UTC-05:00), year-round. MySQL connections use UTC for timestamp
storage and comparisons; API timestamps are converted to EST before display.

### Docker Compose and Ubuntu VM SSH Setup

The Compose `app` service runs FastAPI and mounts a Windows SSH directory into
the container at `/root/.ssh` as read-only. The app uses the private key at
`/root/.ssh/id_ed25519` to authenticate to remote Linux servers and the
`/root/.ssh/known_hosts` file to verify their SSH host keys. The private key
stays on Windows; do not copy it to the VM, into the Docker image, or into the
repository.

#### 1. Prepare the Ubuntu VM

If the VM uses VirtualBox, configure a network adapter that lets the Docker
container reach it (for example, a host-only adapter), then start the VM. Find
its reachable IP address:

```bash
hostname -I
```

Install and start the SSH server on Ubuntu:

```bash
sudo apt install openssh-server
sudo systemctl enable --now ssh
```

The examples below use `192.168.56.101`; replace it with your VM's IP address.

#### 2. Create an SSH key on Windows

In PowerShell, create the directory and generate a key pair. Generate the pair
only if it does not already exist; do not overwrite a key you use elsewhere.
When prompted for a passphrase, leave it empty so the app can use the key for
unattended metric collection.

```powershell
New-Item -ItemType Directory -Force "$HOME\.ssh\health-dashboard"
ssh-keygen -t ed25519 -f "$HOME\.ssh\health-dashboard\id_ed25519"
Get-Content "$HOME\.ssh\health-dashboard\id_ed25519.pub"
```

Copy the complete public-key line printed by `Get-Content`. On Ubuntu, use the
Linux account that will be configured as `SSH_USER` in Compose:

```bash
mkdir -p ~/.ssh
chmod 700 ~/.ssh
nano ~/.ssh/authorized_keys
```

Add the copied public-key line on its own line, save the file, and set its
permissions:

```bash
chmod 600 ~/.ssh/authorized_keys
```

The Ubuntu account's `authorized_keys` contains the **public** key. Keep the
Windows `id_ed25519` private key private.

#### 3. Add the VM host key to `known_hosts`

The host key lets the app verify that it is connecting to the expected VM.
For a verified entry, read the VM's SSH host public key from the Ubuntu console:

```bash
sudo cat /etc/ssh/ssh_host_ed25519_key.pub
```

On Windows, add the VM IP followed by the complete key line. Replace the
example IP if needed; paste the actual `ssh-ed25519 ...` output from Ubuntu:

```powershell
$hostKey = Read-Host "Paste the complete ssh-ed25519 host public key from Ubuntu"
Add-Content "$HOME\.ssh\health-dashboard\known_hosts" "192.168.56.101 $hostKey"
```

The resulting line should start with the VM IP and `ssh-ed25519`. This is a
host public key, not the client key in `id_ed25519.pub`.

#### 4. Configure and test Docker SSH access

In `docker-compose.yml`, set `SSH_USER` to the Ubuntu account that contains the
public key in `~/.ssh/authorized_keys`. The `SSH_KEY_FILE` value should remain
`/root/.ssh/id_ed25519`; Compose mounts the Windows
`$USERPROFILE\.ssh\health-dashboard` directory at `/root/.ssh`.

Test the key and host entry from Windows PowerShell first (replace `bentley`
with your Ubuntu username if needed):

```powershell
ssh -i "$HOME\.ssh\health-dashboard\id_ed25519" `
  -o UserKnownHostsFile="$HOME\.ssh\health-dashboard\known_hosts" `
  -o IdentitiesOnly=yes bentley@192.168.56.101
```

If the test succeeds, ensure `database.py` uses `host="db"` when the app is
running in Docker Compose. `db` is the Compose service name; `127.0.0.1` inside
the app container refers to the app container itself.

Start or rebuild the services from the project directory:

```powershell
docker compose up --build -d
docker compose ps
```

Open `http://localhost:8000/`, sign in, and add the VM using its reachable IP
address and SSH port `22`. The configured `SSH_USER` is used for all registered
remote servers. Metrics should appear after the first successful collection.
If collection fails, inspect the app logs with:

```powershell
docker compose logs --tail 100 app
```