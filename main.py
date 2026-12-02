import asyncio
import ipaddress
import logging
import os
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

import mysql.connector
import psutil
from fastapi import FastAPI, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from auth import verify_password
from database import *
from ssh_monitor import get_remote_health, SSHMonitorError

# IMPORTANT: replace this with your own random 64-char hex string.
SECRET_KEY = "6a6e34449fec654e25d4e03954a4c542ff7cfe1bb592ca95a1f319de4863011b"
logger = logging.getLogger(__name__)
HEALTH_POLL_INTERVAL = int(os.environ.get("HEALTH_POLL_INTERVAL", "3"))

THRESHOLDS = {
    "cpu_warning": 80, "cpu_critical": 95,
    "ram_warning": 85, "ram_critical": 95,
    "disk_warning": 80, "disk_critical": 90,
}
NOTIFICATION_SETTINGS = {"notification_email": ""}
EASTERN_STANDARD_TIME = timezone(timedelta(hours=-5), "EST")


def format_est_timestamp(value: datetime | None) -> str | None:
    if value is None: return None
    if value.tzinfo is None: value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(EASTERN_STANDARD_TIME).isoformat()


# ---------- HTML Template: Login Page ----------
LOGIN_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Login - HiveMind Metrics</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css">
    <link rel="icon" type="image/png" href="/static/brain_logo.png">
    <style>
        body { 
            background-color: #0d111c;
            min-height: 100vh; 
            display: flex; 
            align-items: center; 
            justify-content: center; 
            color: #f8fafc; 
            font-family: system-ui, sans-serif; 
        }
        .login-card {
            max-width: 450px;
            width: 100%;
            margin: 1rem;
            border-radius: 18px;
            background: #12172a !important;
            border: 1px solid #343253 !important;
            box-shadow: 0 20px 70px rgba(0, 0, 0, .45);
        }
        .login-card .form-label { color: #cbd5e1; }
        .login-card .form-control { color: #fff; background: #0a0e17; border-color: #343253; }
        .login-card .form-control:focus { border-color: #a855f7; box-shadow: 0 0 0 .2rem rgba(168, 85, 247, .2); }
        .login-card .input-group-text { color: #c084fc; background: #0a0e17; border-color: #343253; }
        .login-card .btn-primary { color: #160d2b; background: #c084fc; border: 0; font-weight: 700; }
        h2.brand-title { font-family: serif; font-weight: 700; letter-spacing: 2px; color: #ffffff !important; }
    </style>
</head>
<body>
    <div class="login-card card p-4 p-md-5">
        <div class="text-center mb-4">
            <!-- Egg Logo ONLY on login page -->
            <img src="/static/egg_logo.png" alt="Cat Logo" style="width: 110px; height: 110px; border-radius: 50%; object-fit: cover; border: 2px solid #a78bfa; box-shadow: 0 0 15px rgba(167, 139, 250, 0.5); margin-bottom: 15px;">
            <h2 class="brand-title">HIVE MIND</h2>
            <p class="text-secondary small" style="letter-spacing: 5px; text-transform: uppercase; font-size: 0.7rem;">Metrics</p>
            <p class="text-secondary small mt-3">Helping all of your servers think alike.</p>
        </div>
        %%ERROR%%
        <form method="POST" action="/login">
            <div class="mb-3">
                <label class="form-label small">Username</label>
                <div class="input-group">
                    <span class="input-group-text"><i class="fas fa-user"></i></span>
                    <input type="text" class="form-control" name="username" required autofocus>
                </div>
            </div>
            <div class="mb-3">
                <label class="form-label small">Password</label>
                <div class="input-group">
                    <span class="input-group-text"><i class="fas fa-lock"></i></span>
                    <input type="password" class="form-control" name="password" required>
                </div>
            </div>
            <button type="submit" class="btn btn-primary w-100 rounded-3">Sign in</button>
        </form>
    </div>
</body>
</html>
"""

# ---------- HTML Template: Dashboard ----------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Dashboard - HiveMind Metrics</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css">
    <link rel="icon" type="image/png" href="/static/brain_logo.png">
    <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
    <style>
        :root {
            --bg-main: #0b1020;
            --bg-card: #12172a;
            --accent: #a855f7;
            --teal: #2dd4bf;
            --muted: #9aa5bd;
            --line: rgba(190, 170, 255, .16);
        }
        * { box-sizing: border-box; }
        body {
            min-height: 100vh; 
            margin: 0; 
            color: #f8fafc;
            background-color: var(--bg-main);
            font-family: Inter, system-ui, -apple-system, "Segoe UI", sans-serif;
        }
        .sidebar {
            width: 250px; height: 100vh; position: fixed; inset: 0 auto 0 0; z-index: 1000; overflow: hidden; padding: 28px 14px;
            background: linear-gradient(180deg, #1e1b4b 0%, #0f172a 100%);
            border-right: 1px solid var(--line);
        }
        .sidebar-brand { position: relative; z-index: 1; display: flex; flex-direction: column; align-items: center; padding: 10px 12px 24px; margin-bottom: 24px; color: #fff; text-align: center; border-bottom: 1px solid rgba(255,255,255,.1); }
        .sidebar-brand h1 { margin: 10px 0 0; font: 700 1.12rem Georgia, serif; letter-spacing: 1.5px; }
        .sidebar-brand p { margin: 5px 0 15px; color: #c4b5fd; font-size: .62rem; letter-spacing: 4px; text-transform: uppercase; }
        .sidebar .nav { position: relative; z-index: 1; }
        .sidebar .nav-link { display: flex; align-items: center; gap: 10px; padding: 11px 14px; margin: 4px 0; color: var(--muted); font-size: .9rem; border-radius: 9px; transition: background .18s ease, color .18s ease; }
        .sidebar .nav-link:hover { color: #fff; background: rgba(255,255,255,.07); }
        .sidebar .nav-link.active { color: #fff; background: linear-gradient(100deg, #7c22cf, #5214a1); box-shadow: 0 5px 20px rgba(111, 35, 197, .28); }
        .sidebar .nav-link.logout { margin-top: 20px; color: #fda4af; }
        .main-content { min-height: 100vh; margin-left: 250px; padding: 34px clamp(22px, 4vw, 58px) 90px; }

        .overview-header { display: flex; align-items: center; gap: 15px; margin-bottom: 23px; }
        .overview-header img { height: 45px; }
        .page-heading { margin: 0; font-size: clamp(1.5rem, 2.4vw, 2rem); font-weight: 750; letter-spacing: -.03em; }

        .overview-top { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
        .status-row, .filter-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
        .status-row { margin: 0 0 20px; }
        .status-pill { display: inline-flex; align-items: center; gap: 7px; min-height: 34px; padding: 6px 15px; color: var(--muted); font-size: .76rem; font-weight: 600; border: 1px solid var(--line); border-radius: 999px; background: rgba(13, 18, 35, .72); }
        .pill-online { color: var(--teal); border-color: rgba(45, 212, 191, .65); }
        .pill-warning { color: #fbbf24; border-color: rgba(245, 158, 11, .65); }
        .filter-row { margin-bottom: 16px; }
        .filter-btn { padding: 6px 17px; color: #aeb8cc; font-size: .76rem; background: rgba(13, 18, 35, .72); border: 1px solid var(--line); border-radius: 999px; transition: all .18s ease; }
        .filter-btn:hover, .filter-btn.active { color: var(--teal); border-color: var(--teal); box-shadow: 0 0 14px rgba(45, 212, 191, .12); }

        #server-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 410px), 1fr)); gap: 13px; }
        .server-card { position: relative; min-width: 0; padding: 15px 17px 13px; overflow: hidden; background: var(--bg-card); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 8px 28px rgba(0, 0, 0, .22); }
        .server-card::before { content: ""; position: absolute; inset: 0 auto 0 0; width: 3px; background: var(--teal); }
        .server-card-warning::before { background: #fbbf24; }
        .server-card-critical::before, .server-card-offline::before { background: #f43f70; }
        .server-card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; margin-bottom: 11px; }
        .server-name { margin: 0; color: #f8fafc; font-size: .98rem; font-weight: 700; }
        .server-address { display: block; margin-top: 3px; color: var(--muted); font-size: .72rem; }
        .server-actions { display: flex; align-items: center; gap: 8px; }
        .server-state { display: inline-flex; align-items: center; gap: 5px; font-size: .72rem; font-weight: 650; white-space: nowrap; }
        .state-healthy { color: var(--teal); }
        .state-warning { color: #fbbf24; }
        .state-critical, .state-offline { color: #fb7185; }
        .icon-btn { display: grid; place-items: center; width: 29px; height: 29px; padding: 0; color: #aeb8cc; background: transparent; border: 1px solid transparent; border-radius: 7px; }
        .icon-btn:hover { color: #fff; background: rgba(255,255,255,.07); border-color: var(--line); }
        .icon-btn.delete-btn:hover { color: #fb7185; border-color: rgba(251, 113, 133, .4); }
        .metric-row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 15px; }
        .metric { min-width: 0; }
        .metric-top { display: flex; align-items: baseline; gap: 8px; }
        .metric-value { color: #f8fafc; font-size: 1.22rem; font-weight: 720; line-height: 1; }
        .metric-label { color: #aab4ca; font-size: .66rem; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; }
        .metric-empty { color: #7d879e; font-size: 1rem; }
        .sparkline { display: block; width: 100%; height: 22px; margin-top: 7px; overflow: visible; }
        .server-footer { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 10px; color: #7e8aa3; font-size: .66rem; }
        .empty-state { grid-column: 1 / -1; padding: 42px 20px; color: var(--muted); text-align: center; background: rgba(18, 22, 43, .65); border: 1px dashed var(--line); border-radius: 12px; }

        .add-btn { position: fixed; right: 28px; bottom: 25px; z-index: 1001; display: grid; place-items: center; width: 54px; height: 54px; padding: 0; color: #072321; background: var(--teal); border: 0; border-radius: 50%; box-shadow: 0 7px 25px rgba(45, 212, 191, .28); }
        .add-btn:hover { color: #072321; background: #5eead4; transform: translateY(-2px); }

        .admin-title { margin-bottom: 22px; }
        .admin-tabs { display: flex; flex-wrap: wrap; gap: 9px; margin-bottom: 16px; }
        .admin-tab { padding: 8px 17px; color: var(--muted); background: transparent; border: 1px solid var(--line); border-radius: 999px; }
        .admin-tab.active, .admin-tab:hover { color: var(--teal); border-color: var(--teal); }
        .admin-card { padding: clamp(18px, 3vw, 28px); background: var(--bg-card); border: 1px solid var(--line); border-radius: 13px; box-shadow: 0 8px 28px rgba(0,0,0,.2); }
        .admin-card h4 { margin: 0 0 20px; font-size: 1.05rem; }
        .admin-card .form-label { color: #d6dced; font-size: .84rem; }
        .admin-card .form-control { color: #f8fafc; background: #0d1325; border-color: #343253; }
        .admin-card .form-control:focus { background: #0d1325; color: #fff; border-color: var(--accent-bright); box-shadow: 0 0 0 .2rem rgba(168, 85, 247, .18); }
        .admin-note { color: var(--muted); font-size: .82rem; }

        .modal-content { color: #f8fafc; background: #0d111c; border: 1px solid var(--line); border-radius: 14px; }
        .modal-header, .modal-footer { border-color: var(--line); }
        .modal .form-label { color: #d6dced; }
        .modal .form-control { color: #fff; background: #05080f; border-color: #343253; }
        .modal .form-control:focus { color: #fff; background: #05080f; border-color: var(--accent-bright); box-shadow: none; }
        .modal .form-text { color: var(--muted); }
        .btn-primary { color: #fff; background: #812bd0; border-color: #812bd0; }
        .btn-primary:hover { color: #fff; background: #9a45e8; border-color: #9a45e8; }
        .btn-teal { color: #082321; background: var(--teal); border: 0; font-weight: 700; }
        .btn-teal:hover { color: #082321; background: #5eead4; }
        .btn-close-white { filter: invert(1) grayscale(100%) brightness(200%); }

        #historyChart { max-height: 390px; }

        @media (max-width: 760px) {
            .sidebar { width: 76px; padding: 18px 8px; }
            .sidebar-brand { padding: 5px 0 15px; }
            .sidebar-brand h1, .sidebar-brand p { display: none; }
            .sidebar .nav-link { justify-content: center; padding: 12px 4px; font-size: 0; }
            .sidebar .nav-link i { margin: 0 !important; font-size: 1rem; }
            .main-content { margin-left: 76px; padding: 24px 16px 85px; }
            .overview-top { align-items: flex-start; }
            .status-row { gap: 7px; }
            .status-pill { padding: 6px 10px; font-size: .68rem; }
        }
        @media (max-width: 420px) {
            .metric-row { gap: 8px; }
            .metric-top { display: block; }
            .metric-label { display: block; margin-top: 4px; }
            .metric-value { font-size: 1.05rem; }
            .server-card { padding: 13px 12px; }
        }
    </style>
</head>
<body>

    <aside class="sidebar">
        <div class="sidebar-brand">
            <!-- Egg + Brain Logos in sidebar -->
            <img src="/static/egg_logo.png" alt="Cat Logo" style="width: 110px; height: 110px; border-radius: 50%; object-fit: cover; border: 2px solid var(--accent); box-shadow: 0 0 20px rgba(168, 85, 247, 0.5); margin-bottom: 10px;">
            <h1>HIVE MIND</h1>
            <p>Metrics</p>
            <img src="/static/brain_logo.png" alt="Brain Logo" style="width: 80px;">
        </div>
        <nav class="nav flex-column" aria-label="Main navigation">
            <a class="nav-link active" href="#" id="nav-dashboard" onclick="showView('dashboard'); return false;">
                <i class="fas fa-th-large" aria-hidden="true"></i> Dashboard
            </a>
            <a class="nav-link" href="#" id="nav-admin" onclick="showView('admin'); return false;">
                <i class="fas fa-user-cog" aria-hidden="true"></i> Admin
            </a>
            <form id="logoutForm" method="POST" action="/logout">
                <button class="nav-link logout w-100 border-0 bg-transparent text-start" type="submit">
                    <i class="fas fa-sign-out-alt" aria-hidden="true"></i> Log out
                </button>
            </form>
        </nav>
    </aside>

    <main class="main-content">
        <section id="dashboard-view">
            <div class="overview-header">
                <!-- Brain logo next to Overview -->
                <img src="/static/brain_logo.png" alt="Brain Logo">
                <h2 class="page-heading">Overview</h2>
            </div>

            <div class="overview-top">
                <div class="status-row">
                    <span class="status-pill pill-online"><i class="fas fa-circle" aria-hidden="true"></i><span id="stat-online">Loading...</span></span>
                    <span class="status-pill pill-warning"><i class="fas fa-exclamation-triangle" aria-hidden="true"></i><span id="stat-warning">Loading...</span></span>
                </div>
                <span class="status-pill pill-updated"><i class="fas fa-sync-alt" aria-hidden="true"></i><span id="stat-updated">Updated just now</span></span>
            </div>

            <div class="filter-row" role="group" aria-label="Filter servers">
                <button class="filter-btn active" type="button" data-server-filter="all">All</button>
                <button class="filter-btn" type="button" data-server-filter="alerts">Alerts</button>
                <button class="filter-btn" type="button" data-server-filter="offline">Offline</button>
            </div>
            <div id="global-alerts" role="status" aria-live="polite"></div>
            <div id="server-grid">
                <div class="empty-state"><i class="fas fa-spinner fa-spin me-2" aria-hidden="true"></i>Loading servers...</div>
            </div>
        </section>

        <section id="admin-view" style="display: none;">
            <h2 class="page-heading admin-title">Admin Settings</h2>
            <div class="admin-tabs" role="tablist">
                <button class="admin-tab active" data-admin-tab="thresholds" type="button">Alert thresholds</button>
                <button class="admin-tab" data-admin-tab="notifications" type="button">Notifications</button>
                <button class="admin-tab" data-admin-tab="users" type="button">Users</button>
            </div>
            <section class="admin-card" id="tab-thresholds">
                <h4>Alert thresholds (%)</h4>
                <form id="thresholdForm" class="row g-3">
                    <div class="col-md-4"><label class="form-label" for="cpuWarning">CPU warning</label><input class="form-control" id="cpuWarning" type="number" min="0" max="100" required></div>
                    <div class="col-md-4"><label class="form-label" for="cpuCritical">CPU critical</label><input class="form-control" id="cpuCritical" type="number" min="0" max="100" required></div>
                    <div class="col-md-4"><label class="form-label" for="ramWarning">RAM warning</label><input class="form-control" id="ramWarning" type="number" min="0" max="100" required></div>
                    <div class="col-md-4"><label class="form-label" for="ramCritical">RAM critical</label><input class="form-control" id="ramCritical" type="number" min="0" max="100" required></div>
                    <div class="col-md-4"><label class="form-label" for="diskWarning">Disk warning</label><input class="form-control" id="diskWarning" type="number" min="0" max="100" required></div>
                    <div class="col-md-4"><label class="form-label" for="diskCritical">Disk critical</label><input class="form-control" id="diskCritical" type="number" min="0" max="100" required></div>
                    <div class="col-12"><button class="btn btn-teal px-4 py-2 rounded-3" type="submit">Save thresholds</button><span id="thresholdFeedback" class="ms-3 small"></span></div>
                </form>
            </section>
            <section class="admin-card" id="tab-notifications" style="display: none;">
                <h4>External notifications</h4>
                <p class="admin-note mb-4">Configure a notification email address. Email delivery is not configured by this app.</p>
                <form id="notificationForm" class="row g-3">
                    <div class="col-md-6"><label class="form-label" for="inputNotifyEmail">Notification email address</label><input class="form-control" id="inputNotifyEmail" type="email" placeholder="admin@example.com"></div>
                    <div class="col-12"><button class="btn btn-teal px-4 py-2 rounded-3" type="submit">Save settings</button><span id="notifyFeedback" class="ms-3 small"></span></div>
                </form>
            </section>
            <section class="admin-card" id="tab-users" style="display: none;">
                <h4>Users</h4>
                <p class="admin-note mb-0">Create dashboard accounts with the project's user setup utility.</p>
            </section>
        </section>
    </main>

    <button class="btn add-btn" data-bs-toggle="modal" data-bs-target="#addServerModal" aria-label="Add server" title="Add server">
        <i class="fas fa-plus fa-lg" aria-hidden="true"></i>
    </button>

    <div class="modal fade" id="addServerModal" tabindex="-1">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header">
                    <h5 class="modal-title"><i class="fas fa-plus-circle me-2"></i>Add server</h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <form id="addServerForm">
                        <div class="mb-3">
                            <label class="form-label">Server Name *</label>
                            <input type="text" class="form-control" id="inputName" required minlength="3">
                            <div class="invalid-feedback">Name must be at least 3 characters.</div>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">Hostname / IP *</label>
                            <input type="text" class="form-control" id="inputHostname" required>
                        </div>
                        <div class="mb-3">
                            <label class="form-label">SSH Port</label>
                            <input type="number" class="form-control" id="inputPort" value="22" min="1" max="65535">
                            <div class="form-text">For this machine, use localhost or its hostname; SSH is not used.</div>
                        </div>
                        <button type="submit" class="btn btn-primary" id="submitServerBtn">Add Server</button>
                    </form>
                    <div id="formFeedback" class="mt-2"></div>
                </div>
            </div>
        </div>
    </div>

    <div class="modal fade" id="historyModal" tabindex="-1">
        <div class="modal-dialog modal-lg">
            <div class="modal-content">
                <div class="modal-header">
                    <h5 class="modal-title"><i class="fas fa-chart-line me-2 text-accent"></i>History: <span id="historyServerName"></span></h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <div id="historyLoading" class="text-center text-muted py-4">
                        <i class="fas fa-spinner fa-spin fa-2x"></i><br>Loading history...
                    </div>
                    <div id="historyError" class="alert alert-danger d-none"></div>
                    <div id="historyEmpty" class="alert alert-dark d-none border-secondary text-muted">
                        No historical data yet. Metrics are logged every 30 seconds.
                    </div>
                    <div id="historyChartWrapper" class="d-none">
                        <canvas id="historyChart" height="120"></canvas>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        let THRESHOLDS = { cpu_warning: 80, cpu_critical: 95, ram_warning: 85, ram_critical: 95, disk_warning: 80, disk_critical: 90 };
        let currentChart = null;
        let historyRefreshTimer = null;
        const EST_TIME_ZONE = 'Etc/GMT+5';

        function formatEstTime(value = new Date()) {
            const time = new Intl.DateTimeFormat('en-US', { timeZone: EST_TIME_ZONE, hour: 'numeric', minute: '2-digit', second: '2-digit' }).format(new Date(value));
            return `${time} EST`;
        }

        function showView(view) {
            document.getElementById('dashboard-view').style.display = view === 'dashboard' ? 'block' : 'none';
            document.getElementById('admin-view').style.display = view === 'admin' ? 'block' : 'none';
            document.getElementById('nav-dashboard').classList.toggle('active', view === 'dashboard');
            document.getElementById('nav-admin').classList.toggle('active', view === 'admin');
        }

        function switchAdminTab(tab) {
            document.querySelectorAll('[data-admin-tab]').forEach(button => {
                button.classList.toggle('active', button.dataset.adminTab === tab);
            });
            ['thresholds', 'notifications', 'users'].forEach(name => {
                document.getElementById(`tab-${name}`).style.display = name === tab ? 'block' : 'none';
            });
        }

        function showFeedback(elementId, message, isError = false) {
            const element = document.getElementById(elementId);
            element.textContent = message;
            element.className = `ms-3 small ${isError ? 'text-danger' : 'text-success'}`;
        }

        async function loadAdminSettings() {
            const response = await fetch('/admin/settings');
            if (response.status === 401) { window.location.href = '/login'; return; }
            if (!response.ok) throw new Error('Failed to load admin settings');
            const settings = await response.json();
            THRESHOLDS = settings.thresholds;
            document.getElementById('inputNotifyEmail').value = settings.notification_email;
            Object.entries({ cpu_warning: 'cpuWarning', cpu_critical: 'cpuCritical', ram_warning: 'ramWarning', ram_critical: 'ramCritical', disk_warning: 'diskWarning', disk_critical: 'diskCritical' }).forEach(([key, id]) => { document.getElementById(id).value = THRESHOLDS[key]; });
        }

        document.querySelectorAll('[data-admin-tab]').forEach(button => {
            button.addEventListener('click', () => switchAdminTab(button.dataset.adminTab));
        });

        let serverFilter = 'all';
        const metricSamples = new Map();
        document.querySelectorAll('[data-server-filter]').forEach(button => {
            button.addEventListener('click', () => {
                serverFilter = button.dataset.serverFilter;
                document.querySelectorAll('[data-server-filter]').forEach(filterButton => { filterButton.classList.toggle('active', filterButton === button); });
                loadDashboard();
            });
        });

        document.getElementById('thresholdForm').addEventListener('submit', async event => {
            event.preventDefault();
            const thresholds = {
                cpu_warning: Number(document.getElementById('cpuWarning').value), cpu_critical: Number(document.getElementById('cpuCritical').value),
                ram_warning: Number(document.getElementById('ramWarning').value), ram_critical: Number(document.getElementById('ramCritical').value),
                disk_warning: Number(document.getElementById('diskWarning').value), disk_critical: Number(document.getElementById('diskCritical').value)
            };
            try {
                const response = await fetch('/admin/settings/thresholds', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(thresholds) });
                const result = await response.json();
                if (!response.ok) throw new Error(result.detail || 'Failed to save thresholds');
                THRESHOLDS = result.thresholds;
                showFeedback('thresholdFeedback', 'Thresholds saved.');
                loadDashboard();
            } catch (error) { showFeedback('thresholdFeedback', error.message, true); }
        });

        document.getElementById('notificationForm').addEventListener('submit', async event => {
            event.preventDefault();
            try {
                const response = await fetch('/admin/settings/email', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: document.getElementById('inputNotifyEmail').value }) });
                const result = await response.json();
                if (!response.ok) throw new Error(result.detail || 'Failed to save notification settings');
                showFeedback('notifyFeedback', 'Settings saved.');
            } catch (error) { showFeedback('notifyFeedback', error.message, true); }
        });

        function checkMetrics(cpu, ram, disk) {
            let alerts = [];
            if (Number.isFinite(cpu)) {
                if (cpu >= THRESHOLDS.cpu_critical) alerts.push(`CRITICAL: CPU ${cpu}%`);
                else if (cpu >= THRESHOLDS.cpu_warning) alerts.push(`WARNING: CPU ${cpu}%`);
            }
            if (Number.isFinite(ram)) {
                if (ram >= THRESHOLDS.ram_critical) alerts.push(`CRITICAL: RAM ${ram}%`);
                else if (ram >= THRESHOLDS.ram_warning) alerts.push(`WARNING: RAM ${ram}%`);
            }
            if (Number.isFinite(disk)) {
                if (disk >= THRESHOLDS.disk_critical) alerts.push(`CRITICAL: Disk ${disk}%`);
                else if (disk >= THRESHOLDS.disk_warning) alerts.push(`WARNING: Disk ${disk}%`);
            }
            return alerts;
        }

        function escapeHtml(value) {
            return String(value ?? '').replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]);
        }

        function renderMetric(serverId, label, value, warning, critical) {
            if (!Number.isFinite(value)) {
                return `<div class="metric"><div class="metric-top"><span class="metric-value metric-empty">--</span><span class="metric-label">${label}</span></div><div class="metric-label mt-2">No data</div></div>`;
            }
            const percent = Math.max(0, Math.min(100, value));
            const color = percent >= critical ? '#fb7185' : percent >= warning ? '#fbbf24' : '#2dd4bf';
            const key = `${serverId}:${label}`;
            const samples = metricSamples.get(key) || [];
            samples.push(percent);
            if (samples.length > 24) samples.shift();
            metricSamples.set(key, samples);
            const points = samples.map((sample, index) => {
                const x = samples.length === 1 ? 120 : index * 120 / (samples.length - 1);
                const y = 27 - sample * 0.24;
                return `${x.toFixed(1)},${y.toFixed(1)}`;
            }).join(' ');

            return `<div class="metric"><div class="metric-top"><span class="metric-value">${percent.toFixed(0)}%</span><span class="metric-label">${label}</span></div><svg class="sparkline" viewBox="0 0 120 30" preserveAspectRatio="none" aria-hidden="true"><polyline points="${points}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"></polyline></svg></div>`;
        }

        async function loadDashboard() {
            try {
                const response = await fetch('/servers');
                if (response.status === 401) { window.location.href = '/login'; return; }
                if (!response.ok) throw new Error('Failed to fetch servers');
                const servers = await response.json();

                const grid = document.getElementById('server-grid');
                if (!servers || servers.length === 0) {
                    grid.innerHTML = `<div class="empty-state"><i class="fas fa-server mb-2" aria-hidden="true"></i><br>No servers registered yet. Use the + button to add one.</div>`;
                    document.getElementById('stat-online').textContent = '0 online';
                    document.getElementById('stat-warning').textContent = '0 need attention';
                    document.getElementById('stat-updated').textContent = 'Updated just now';
                    return;
                }

                let cardsHtml = '';
                let onlineCount = 0;
                let warningCount = 0;
                const cards = [];

                const results = await Promise.all(servers.map(async server => {
                    try {
                        const response = await fetch(`/servers/${server.id}/health`);
                        if (!response.ok) throw new Error("Health request failed");
                        return { ...server, health: await response.json() };
                    } catch {
                        return { ...server, health: { status: "offline" } };
                    }
                }));

                results.forEach(server => {
                    const health = server.health;
                    const metrics = { cpu: health.cpu_percent ?? 0, ram: health.ram_percent ?? 0, disk: health.disk_percent ?? 0 };
                    server.status = health.status;
                    const alerts = checkMetrics(metrics.cpu, metrics.ram, metrics.disk);
                    const isOffline = server.status !== 'online';
                    const hasMetrics = Number.isFinite(metrics.cpu) || Number.isFinite(metrics.ram) || Number.isFinite(metrics.disk);
                    const needsAttention = isOffline || alerts.length > 0;
                    const isCritical = isOffline || alerts.some(alert => alert.includes('CRITICAL'));
                    const cardState = isOffline ? 'offline' : isCritical ? 'critical' : alerts.length ? 'warning' : 'healthy';
                    if (server.status === 'online') onlineCount += 1;
                    if (needsAttention) warningCount += 1;

                    cardsHtml += `
                        <article class="server-card server-card-${cardState}" data-server-state="${cardState}">
                            <div class="server-card-top">
                                <div>
                                    <h3 class="server-name">${escapeHtml(server.name)}</h3>
                                    <span class="server-address">${escapeHtml(server.hostname)} : ${escapeHtml(server.ssh_port)}</span>
                                </div>
                                <div class="server-actions">
                                    <span class="server-state state-${cardState}"><i class="fas fa-circle" aria-hidden="true"></i>${cardState}</span>
                                    <button class="icon-btn history-btn" data-id="${server.id}" data-name="${escapeHtml(server.name)}" title="View history" aria-label="View history for ${escapeHtml(server.name)}">
                                        <i class="fas fa-chart-line" aria-hidden="true"></i>
                                    </button>
                                    <button class="icon-btn delete-btn" data-id="${server.id}" data-name="${escapeHtml(server.name)}" title="Delete server" aria-label="Delete ${escapeHtml(server.name)}">
                                        <i class="fas fa-trash" aria-hidden="true"></i>
                                    </button>
                                </div>
                            </div>
                            <div class="metric-row">
                                ${renderMetric(server.id, 'CPU', metrics.cpu, THRESHOLDS.cpu_warning, THRESHOLDS.cpu_critical)}
                                ${renderMetric(server.id, 'RAM', metrics.ram, THRESHOLDS.ram_warning, THRESHOLDS.ram_critical)}
                                ${renderMetric(server.id, 'Disk', metrics.disk, THRESHOLDS.disk_warning, THRESHOLDS.disk_critical)}
                            </div>
                            <div class="server-footer">
                                <span>${hasMetrics ? (alerts.length ? escapeHtml(alerts[0]) : 'All metrics within thresholds') : 'Waiting for first health sample'}</span>
                                <span>${server.logged_at ? `Updated ${formatEstTime(server.logged_at)}` : 'No sample yet'}</span>
                            </div>
                        </article>
                    `;
                    cards.push({ html: cardsHtml, state: cardState, needsAttention, isOffline });
                    cardsHtml = '';
                });

                grid.innerHTML = cards.filter(card => serverFilter === 'all' || (serverFilter === 'alerts' && card.needsAttention) || (serverFilter === 'offline' && card.isOffline)).map(card => card.html).join('') || `<div class="empty-state">No servers match this filter.</div>`;

                document.getElementById('stat-online').textContent = `${onlineCount} online`;
                document.getElementById('stat-warning').textContent = `${warningCount} need attention`;
                document.getElementById('stat-updated').textContent = `Updated ${formatEstTime()}`;
            } catch (error) {
                document.getElementById('server-grid').innerHTML = `<div class="empty-state text-danger">Failed to load servers: ${escapeHtml(error.message)}</div>`;
            }
        }

        document.getElementById('addServerForm').addEventListener('submit', async function(e) {
            e.preventDefault();
            const name = document.getElementById('inputName').value.trim();
            const hostname = document.getElementById('inputHostname').value.trim();
            const ssh_port = parseInt(document.getElementById('inputPort').value) || 22;
            const feedback = document.getElementById('formFeedback');
            feedback.innerHTML = '';

            if (name.length < 3) { feedback.innerHTML = '<div class="text-danger">Name must be at least 3 characters.</div>'; return; }
            if (!hostname) { feedback.innerHTML = '<div class="text-danger">Hostname is required.</div>'; return; }

            try {
                const response = await fetch('/servers', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, hostname, ssh_port }) });
                if (response.status === 401) { window.location.href = '/login'; return; }
                const raw = await response.text();
                let result; try { result = JSON.parse(raw); } catch { result = { detail: raw.slice(0, 300) || 'Server returned a non-JSON response.' }; }
                if (response.ok) {
                    feedback.innerHTML = '<div class="text-success">Server added successfully!</div>';
                    setTimeout(() => { const modal = bootstrap.Modal.getInstance(document.getElementById('addServerModal')); modal.hide(); loadDashboard(); }, 1000);
                } else { feedback.innerHTML = `<div class="text-danger">Error ${response.status}: ${result.detail || 'Unknown error'}</div>`; }
            } catch (err) { feedback.innerHTML = `<div class="text-danger">Network error: ${err.message}</div>`; }
        });

        document.addEventListener('click', async function(e) {
            const btn = e.target.closest('.delete-btn');
            if (!btn) return;
            if (!confirm(`Delete server "${btn.dataset.name}"? This cannot be undone.`)) return;
            try {
                const response = await fetch(`/servers/${btn.dataset.id}`, { method: 'DELETE' });
                if (response.ok) loadDashboard();
                else alert(`Error deleting server`);
            } catch (err) { alert(`Network error: ${err.message}`); }
        });

        document.addEventListener('click', async function(e) {
            const btn = e.target.closest('.history-btn');
            if (!btn) return;

            const id = btn.dataset.id;
            document.getElementById('historyServerName').textContent = btn.dataset.name;
            document.getElementById('historyLoading').classList.remove('d-none');
            document.getElementById('historyError').classList.add('d-none');
            document.getElementById('historyEmpty').classList.add('d-none');
            document.getElementById('historyChartWrapper').classList.add('d-none');

            const modalEl = document.getElementById('historyModal');
            new bootstrap.Modal(modalEl).show();

            async function fetchAndRender() {
                try {
                    const response = await fetch(`/health/history/${id}?limit=120`);
                    const rows = await response.json();
                    document.getElementById('historyLoading').classList.add('d-none');

                    if (!rows || rows.length === 0) {
                        document.getElementById('historyEmpty').classList.remove('d-none');
                        document.getElementById('historyChartWrapper').classList.add('d-none');
                        return;
                    }
                    document.getElementById('historyEmpty').classList.add('d-none');
                    document.getElementById('historyChartWrapper').classList.remove('d-none');

                    const labels = rows.map(r => new Date(r.logged_at).toLocaleTimeString());
                    const cpuData = rows.map(r => r.cpu_percent);
                    const ramData = rows.map(r => r.ram_percent);
                    const diskData = rows.map(r => r.disk_percent);

                    if (currentChart) {
                        currentChart.data.labels = labels;
                        currentChart.data.datasets[0].data = cpuData;
                        currentChart.data.datasets[1].data = ramData;
                        currentChart.data.datasets[2].data = diskData;
                        currentChart.update('none');
                        return;
                    }

                    const ctx = document.getElementById('historyChart').getContext('2d');
                    currentChart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: labels,
                            datasets: [
                                { label: 'CPU %', data: cpuData, borderColor: '#a855f7', backgroundColor: 'rgba(168, 85, 247, 0.1)', tension: 0.3, fill: true, pointRadius: 0 },
                                { label: 'RAM %', data: ramData, borderColor: '#2dd4bf', backgroundColor: 'rgba(45, 212, 191, 0.1)', tension: 0.3, fill: true, pointRadius: 0 },
                                { label: 'Disk %', data: diskData, borderColor: '#f59e0b', backgroundColor: 'rgba(245, 158, 11, 0.1)', tension: 0.3, fill: true, pointRadius: 0 }
                            ]
                        },
                        options: {
                            responsive: true, animation: false, interaction: { mode: 'index', intersect: false },
                            plugins: { legend: { labels: { color: '#fff' } } },
                            scales: {
                                y: { beginAtZero: true, max: 100, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#94a3b8' } },
                                x: { grid: { display: false }, ticks: { color: '#94a3b8', maxTicksLimit: 8 } }
                            }
                        }
                    });
                } catch (err) { console.error(err); }
            }

            await fetchAndRender();
            historyRefreshTimer = setInterval(fetchAndRender, 30_000);

            modalEl.addEventListener('hidden.bs.modal', function cleanup() {
                if (historyRefreshTimer) clearInterval(historyRefreshTimer);
                if (currentChart) { currentChart.destroy(); currentChart = null; }
                modalEl.removeEventListener('hidden.bs.modal', cleanup);
            }, { once: true });
        });

        document.addEventListener('DOMContentLoaded', () => {
            loadDashboard();
            setInterval(loadDashboard, 5000);
        });
    </script>
</body>
</html>
"""


async def lifespan(app: FastAPI):
    create_tables()
    health_task = asyncio.create_task(collect_health())
    try:
        yield
    finally:
        health_task.cancel()
        with suppress(asyncio.CancelledError):
            await health_task


app = FastAPI(lifespan=lifespan)
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
    name="static",
)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)


@app.get("/")
def home():
    return {"message": "Health Dashboard API is running"}


def require_login(request: Request):
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


class EmailSettings(BaseModel):
    email: str


class ThresholdSettings(BaseModel):
    cpu_warning: int = Field(ge=0, le=100)
    cpu_critical: int = Field(ge=0, le=100)
    ram_warning: int = Field(ge=0, le=100)
    ram_critical: int = Field(ge=0, le=100)
    disk_warning: int = Field(ge=0, le=100)
    disk_critical: int = Field(ge=0, le=100)


@app.get("/admin/settings")
def get_admin_settings(request: Request):
    require_login(request)
    return {
        "notification_email": NOTIFICATION_SETTINGS["notification_email"],
        "thresholds": THRESHOLDS,
    }


@app.post("/admin/settings/email")
def update_email_settings(settings: EmailSettings, request: Request):
    require_login(request)
    email = settings.email.strip()
    if email and (len(email) > 254 or "@" not in email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    NOTIFICATION_SETTINGS["notification_email"] = email
    return {"message": "Settings updated", "email": email}


@app.post("/admin/settings/thresholds")
def update_threshold_settings(settings: ThresholdSettings, request: Request):
    require_login(request)
    values = settings.model_dump()
    for metric in ("cpu", "ram", "disk"):
        if values[f"{metric}_warning"] >= values[f"{metric}_critical"]:
            raise HTTPException(status_code=400,
                                detail=f"{metric.upper()} critical threshold must be higher than its warning threshold.")
    THRESHOLDS.update(values)
    return {"message": "Thresholds updated", "thresholds": THRESHOLDS}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("user"):
        return RedirectResponse(url="/dashboard", status_code=302)
    return LOGIN_TEMPLATE.replace("%%ERROR%%", "")


@app.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    connection = get_connection()
    user_row = None
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, username, password_hash, salt FROM users WHERE username = %s", (username,))
            user_row = cursor.fetchone()
        finally:
            cursor.close()
    finally:
        connection.close()

    if user_row and verify_password(password, user_row["salt"], user_row["password_hash"]):
        request.session["user"] = user_row["username"]
        return RedirectResponse(url="/dashboard", status_code=303)

    error_html = '<div class="alert alert-danger mb-3"><i class="fas fa-exclamation-triangle me-2"></i>Invalid username or password.</div>'
    return HTMLResponse(LOGIN_TEMPLATE.replace("%%ERROR%%", error_html), status_code=401)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=302)


class ServerCreate(BaseModel):
    name: str
    hostname: str
    ssh_port: int = 22


@app.get("/servers/{server_id}/health")
def get_server_health(server_id: int, request: Request):
    require_login(request)
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, name, hostname, ssh_port FROM servers WHERE id = %s", (server_id,))
            server = cursor.fetchone()
        finally:
            cursor.close()
    finally:
        connection.close()

    if not server:
        raise HTTPException(404, "Server not found")

    if server["hostname"].lower() == socket.gethostname().lower():
        return {
            "status": "online", "cpu_percent": psutil.cpu_percent(interval=1),
            "ram_percent": psutil.virtual_memory().percent,
            "disk_percent": psutil.disk_usage(os.path.abspath(os.sep)).percent
        }

    try:
        ssh_usernames = {"192.168.56.101": "seed", "192.168.56.10": "kali"}
        ssh_username = ssh_usernames.get(server["hostname"])
        if not ssh_username:
            raise SSHMonitorError(f"No SSH username configured for {server['hostname']}")
        metrics = get_remote_health(hostname=server["hostname"], username=ssh_username, port=server["ssh_port"])
        return {"status": "online", **metrics}
    except (SSHMonitorError, KeyError):
        return {"status": "offline", "cpu_percent": None, "ram_percent": None, "disk_percent": None}


@app.post("/servers", status_code=201)
def add_server(request: Request, server: ServerCreate):
    require_login(request)
    if len(server.name.strip()) < 3: raise HTTPException(status_code=400, detail="Name must be at least 3 characters.")
    if not server.hostname.strip(): raise HTTPException(status_code=400, detail="Hostname is required.")
    if not (1 <= server.ssh_port <= 65535): raise HTTPException(status_code=400,
                                                                detail="SSH port must be between 1 and 65535.")

    connection = get_connection()
    cursor = connection.cursor()
    try:
        cursor.execute("INSERT INTO servers (NAME, hostname, ssh_port) VALUES (%s, %s, %s)",
                       (server.name, server.hostname, server.ssh_port))
        connection.commit()
        return {"message": "Server added successfully!", "id": cursor.lastrowid}
    except mysql.connector.Error as db_err:
        raise HTTPException(status_code=500, detail=f"Database error: {db_err.msg}")
    finally:
        cursor.close()
        connection.close()


@app.get("/servers")
def get_servers(request: Request):
    require_login(request)
    connection = get_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT s.id, s.name, s.hostname, s.ssh_port, h.cpu_percent, h.ram_percent, h.disk_percent, h.logged_at,
                CASE
                    WHEN h.logged_at IS NULL THEN 'unknown'
                    WHEN h.logged_at < NOW() - INTERVAL 2 MINUTE THEN 'offline'
                    ELSE 'online'
                END AS status
            FROM servers AS s
            LEFT JOIN server_health_log AS h ON h.server_id = s.id AND h.logged_at = (SELECT MAX(h2.logged_at) FROM server_health_log AS h2 WHERE h2.server_id = s.id)
            ORDER BY s.id
        """)
        servers = cursor.fetchall()
        for server in servers:
            server["logged_at"] = format_est_timestamp(server["logged_at"])
        return servers
    except mysql.connector.Error as db_err:
        raise HTTPException(status_code=500, detail=f"Database error: {db_err.msg}")
    finally:
        cursor.close()
        connection.close()


@app.get("/health/history/{server_id}")
def get_health_history(server_id: int, request: Request, limit: int = 120):
    require_login(request)
    if not 1 <= limit <= 500: raise HTTPException(status_code=400, detail="Limit must be between 1 and 500.")
    connection = get_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT cpu_percent, ram_percent, disk_percent, logged_at
            FROM server_health_log
            WHERE server_id = %s
            ORDER BY logged_at DESC
            LIMIT %s
        """, (server_id, limit))
        rows = cursor.fetchall()
        rows.reverse()
        for row in rows:
            row["logged_at"] = format_est_timestamp(row["logged_at"])
        return rows
    except mysql.connector.Error as db_err:
        raise HTTPException(status_code=500, detail=f"Database error: {db_err.msg}")
    finally:
        cursor.close()
        connection.close()


@app.delete("/servers/{server_id}")
def delete_server(server_id: int, request: Request):
    require_login(request)
    connection = get_connection()
    cursor = connection.cursor()
    try:
        # 1. Delete the health logs first to prevent Foreign Key errors
        cursor.execute("DELETE FROM server_health_log WHERE server_id = %s", (server_id,))

        # 2. Now delete the server itself
        cursor.execute("DELETE FROM servers WHERE id = %s", (server_id,))
        connection.commit()

        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Server not found.")

        return {"message": f"Server {server_id} deleted."}
    except mysql.connector.Error as db_err:
        print(f"DELETE ERROR: {db_err}")
        raise HTTPException(status_code=500, detail=f"Database error: {db_err.msg}")
    finally:
        cursor.close()
        connection.close()


@app.get("/health")
def get_system_health():
    return {
        "user": psutil.users()[0].name if psutil.users() else "System",
        "net_if_stats": psutil.net_if_addrs(),
        "cpu_percent": psutil.cpu_percent(interval=1),
        "ram_percent": psutil.virtual_memory().percent,
        "disk_percent": psutil.disk_usage(os.path.abspath(os.sep)).percent
    }


class HealthLogCreate(BaseModel):
    server_id: int
    cpu_percent: float
    ram_percent: float
    disk_percent: float


def _is_local_server(hostname: str) -> bool:
    normalized_hostname = hostname.strip().strip("[]").rstrip(".").casefold()
    if normalized_hostname in {"localhost", "localhost.localdomain", socket.gethostname().rstrip(".").casefold(),
                               socket.getfqdn().rstrip(".").casefold()}:
        return True
    local_addresses = {"127.0.0.1", "::1"}
    for interface_addresses in psutil.net_if_addrs().values():
        for address in interface_addresses:
            try:
                local_addresses.add(ipaddress.ip_address(address.address.split("%", 1)[0]).compressed)
            except ValueError:
                continue
    try:
        target_address = ipaddress.ip_address(normalized_hostname).compressed
    except ValueError:
        try:
            resolved = socket.getaddrinfo(normalized_hostname, None, type=socket.SOCK_STREAM)
            target_addresses = {ipaddress.ip_address(r[4][0].split("%", 1)[0]).compressed for r in resolved}
        except socket.gaierror:
            return False
    else:
        target_addresses = {target_address}
    return bool(target_addresses & local_addresses)


def get_local_health() -> dict:
    return {
        "cpu_percent": round(psutil.cpu_percent(interval=0.1), 2),
        "ram_percent": round(psutil.virtual_memory().percent, 2),
        "disk_percent": round(psutil.disk_usage(os.path.abspath(os.sep)).percent, 2),
    }


def collect_health_once():
    connection = get_connection()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, hostname, ssh_port FROM servers")
        finally:
            servers = cursor.fetchall()
    finally:
        connection.close()

    if not servers: return
    username = os.environ.get("SSH_USER")
    key_filename = os.environ.get("SSH_KEY_FILE") or None

    for server in servers:
        try:
            if _is_local_server(server["hostname"]):
                metrics = get_local_health()
            elif not username:
                continue
            else:
                metrics = get_remote_health(hostname=server["hostname"], username=username, port=server["ssh_port"],
                                            key_filename=key_filename)
        except Exception as exc:
            continue

        connection = get_connection()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "INSERT INTO server_health_log (server_id, cpu_percent, ram_percent, disk_percent) VALUES (%s, %s, %s, %s)",
                    (server["id"], metrics["cpu_percent"], metrics["ram_percent"], metrics["disk_percent"]))
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()


async def collect_health():
    while True:
        loop = asyncio.get_running_loop()
        collection_started = loop.time()
        try:
            await asyncio.to_thread(collect_health_once)
        except Exception:
            pass
        elapsed = loop.time() - collection_started
        await asyncio.sleep(max(0, HEALTH_POLL_INTERVAL - elapsed))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request):
    if not request.session.get("user"):
        return RedirectResponse(url="/login", status_code=302)
    return HTML_TEMPLATE
