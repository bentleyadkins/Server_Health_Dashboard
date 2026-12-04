# Server Health Dashboard

UTC Senior Capstone Project - A dashboard application that monitors the health meterics of servers using XAMPP, Docker, and Python FastAPI package.

## Prerequistes

1. Download XAMPP for hosting the mySQL server on your local machine. If you already have a database you will need to change the parameters in database.py to make the connection.

[XAMPP Download](https://www.apachefriends.org/download.html)

2. Download Docker Desktop for your machine to host the Docker container.

[Docker (Windows Download)](https://docs.docker.com/desktop/setup/install/windows-install/)

[Docker (Linux Download)](https://docs.docker.com/desktop/setup/install/linux/)

## Quickstart/Docker Build

The quickstart steps will take you through building up the docker container and running the FastAPI application. 

1. Navigate to the Dockerfile Repo and build up the container
```
docker build -t server_heath_dashboard .
```

2. Run the container and expose port 8000 with the FastAPI application
```
docker run -d --name server_health_dashboard -p 8000:8000 server_health_dashboard
```

3. This creates a docker service image spinning up the mysql database
```
docker compose up -d
```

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
$env:SSH_USER = # CASE by CASE username is to be used
$env:SSH_KEY_FILE = "$HOME\.ssh\health-dashboard\id_ed25519"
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
private keys into the image. This repository's Docker Compose file mounts
`%USERPROFILE%\.ssh\health-dashboard` read-only as `/root/.ssh`; put the
container's `id_ed25519` and `known_hosts` files in that Windows folder. Local
metrics collected in Docker describe the container environment, not necessarily
the physical host.

The dashboard's Admin view lets you change CPU, RAM, and disk alert thresholds,
configure a notification email address, and view a server's recent metric
history. Thresholds and the notification address are held in memory and reset
when the app restarts. Email delivery is not configured; saving an address does
not send email.

All dashboard and history timestamps are displayed in fixed Eastern Standard
Time (EST, UTC-05:00), year-round. MySQL connections use UTC for timestamp
storage and comparisons; API timestamps are converted to EST before display.

### Ubuntu VM SSH Setup (VirtualBox and Windows)

The commands below use the Ubuntu username and VM address
`192.168.56.101`. Replace them if your VM uses a different username or IP. Make sure to change your username to your linux username for making the connection

1. Configure VirtualBox networking:
   - Shut down the Ubuntu VM.
   - Open VirtualBox **Settings > Network > Adapter 2**.
   - Enable the adapter and set **Attached to** to **Host-only Adapter**.
   - Select **VirtualBox Host-Only Ethernet Adapter**, save, and start Ubuntu.

2. Find the VM IP. Run this in Ubuntu:

   ```bash
   hostname -I
   ```

   In Windows PowerShell, check the host-only adapter:

   ```powershell
   ipconfig
   ```

   The examples in this guide use `192.168.56.1` for Windows and
   `192.168.56.101` for Ubuntu.

3. Install and start the SSH server in Ubuntu:

   ```bash
   sudo apt update
   sudo apt install -y openssh-server
   sudo systemctl enable --now ssh
   sudo systemctl status ssh --no-pager
   ```

4. Create a key for the dashboard in Windows PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\.ssh\health-dashboard" | Out-Null
   if (-not (Test-Path "$HOME\.ssh\health-dashboard\id_ed25519")) {
       ssh-keygen -t ed25519 -f "$HOME\.ssh\health-dashboard\id_ed25519"
   }
   ```

   The Docker setup expects a key it can use unattended. For this dedicated VM
   key, leave the passphrase blank when prompted; keep the private key in this
   folder and do not share it.

5. Add the public key to the Ubuntu account. Change username to your username. Run this in PowerShell; it will prompt for your Ubuntu password:

   ```powershell
   Get-Content "$HOME\.ssh\health-dashboard\id_ed25519.pub" | ssh username@192.168.56.101 "umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys; chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys"
   ```

6. Test key authentication and save the host key. Run both commands in
   PowerShell:

   ```powershell
   ssh -i "$HOME\.ssh\health-dashboard\id_ed25519" username@192.168.56.101
   ssh -i "$HOME\.ssh\health-dashboard\id_ed25519" -o "UserKnownHostsFile=$HOME\.ssh\health-dashboard\known_hosts" username@192.168.56.101
   ```

   The first command saves the host key for a locally running app. The second
   saves it where Docker can read it. On first connection, confirm the address
   is `192.168.56.101` and type `yes` at the host-key prompt. Type `exit` after
   each successful login.

7. Start the dashboard with Docker from the repository folder in PowerShell:

   ```powershell
   docker compose up -d --build
   docker compose ps
   ```

   Compose sets `SSH_USER` and `SSH_KEY_FILE` to
   `/root/.ssh/id_ed25519`. The mounted folder must contain `id_ed25519` and
   `known_hosts`.

   Alternatively, to run FastAPI directly in Windows PowerShell (with the
   database available), use:

   ```powershell
   $env:SSH_USER = # Change to your ssh_user
   $env:SSH_KEY_FILE = "$HOME\.ssh\health-dashboard\id_ed25519"
   $env:HEALTH_POLL_INTERVAL = "3"
   py -m uvicorn main:app --reload
   ```

8. Open `http://127.0.0.1:8000`, sign in, and add a server with name
   `Ubuntu VM`, hostname `192.168.56.101`, and SSH port `22`. Metrics should
   appear after the next collection cycle. To check Docker app errors, run:

   ```powershell
   docker compose logs --tail 50 app
   ```