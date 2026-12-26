
import os
import io
import csv
import sqlite3
import secrets

from pathlib import Path
from datetime import datetime, date
from typing import Optional

from fastapi import FastAPI, HTTPException, Depends
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

app = FastAPI(title="Employee QR Attendance System")

DB_PATH = Path(__file__).with_name("employees.db")

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "ChangeMe123!")

security = HTTPBasic()


# =====================================================
# DATABASE
# =====================================================

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def initialize_database():

    with get_db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS employees (
                employee_id TEXT PRIMARY KEY,
                employee_name TEXT NOT NULL,
                department TEXT,
                status TEXT NOT NULL DEFAULT 'Active'
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id TEXT NOT NULL,
                employee_name TEXT,
                department TEXT,
                scan_status TEXT NOT NULL,
                message TEXT,
                scan_time TEXT NOT NULL
            )
        """)

        demo_employees = [
            ("EMP001", "Yash", "Technology", "Active"),
            ("EMP002", "Rahul", "Operations", "Active"),
            ("EMP003", "Amit", "HR", "Inactive"),
            ("EMP004", "Priya", "Finance", "Active")
        ]

        conn.executemany("""
            INSERT OR IGNORE INTO employees
            (employee_id, employee_name, department, status)
            VALUES (?, ?, ?, ?)
        """, demo_employees)


initialize_database()


# =====================================================
# ADMIN AUTHENTICATION
# =====================================================

def verify_admin(
    credentials: HTTPBasicCredentials = Depends(security)
):

    username_ok = secrets.compare_digest(
        credentials.username,
        ADMIN_USERNAME
    )

    password_ok = secrets.compare_digest(
        credentials.password,
        ADMIN_PASSWORD
    )

    if not (username_ok and password_ok):

        raise HTTPException(
            status_code=401,
            detail="Invalid admin credentials",
            headers={"WWW-Authenticate": "Basic"}
        )

    return credentials.username


# =====================================================
# REQUEST MODELS
# =====================================================

class ScanRequest(BaseModel):
    employee_id: str


class EmployeeRequest(BaseModel):
    employee_id: str
    employee_name: str
    department: str = "General"
    status: str = "Active"


# =====================================================
# SCANNER PAGE
# =====================================================

@app.get("/", response_class=HTMLResponse)
def home():
    return SCANNER_HTML


# =====================================================
# QR SCAN VALIDATION
# =====================================================

@app.post("/scan")
def scan_qr(request: ScanRequest):

    employee_id = request.employee_id.strip().upper()

    if not employee_id:
        return {
            "success": False,
            "message": "Empty QR code"
        }

    with get_db() as conn:

        employee = conn.execute("""
            SELECT employee_id, employee_name, department, status
            FROM employees
            WHERE employee_id = ?
        """, (employee_id,)).fetchone()

        scan_time = datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S"
        )

        if employee is None:

            status = "Invalid"
            message = "Employee ID not registered"
            employee_name = None
            department = None

        elif employee["status"] != "Active":

            status = "Inactive"
            message = "Employee is inactive"
            employee_name = employee["employee_name"]
            department = employee["department"]

        else:

            status = "Valid"
            message = "Employee verified successfully"
            employee_name = employee["employee_name"]
            department = employee["department"]

        conn.execute("""
            INSERT INTO scans
            (
                employee_id,
                employee_name,
                department,
                scan_status,
                message,
                scan_time
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            employee_id,
            employee_name,
            department,
            status,
            message,
            scan_time
        ))

    if status != "Valid":

        print("REJECTED:", employee_id, status)

        return {
            "success": False,
            "employee_id": employee_id,
            "employee_name": employee_name,
            "message": message,
            "status": status
        }

    print("VERIFIED:", employee_id, employee_name)

    return {
        "success": True,
        "employee_id": employee_id,
        "employee_name": employee_name,
        "department": department,
        "time": scan_time,
        "message": message
    }


# =====================================================
# ADMIN DASHBOARD
# =====================================================

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(admin: str = Depends(verify_admin)):
    return DASHBOARD_HTML


# =====================================================
# DASHBOARD DATA API
# =====================================================

@app.get("/api/dashboard")
def dashboard_data(admin: str = Depends(verify_admin)):

    today = date.today().isoformat()

    with get_db() as conn:

        total = conn.execute("""
            SELECT COUNT(*) FROM employees
        """).fetchone()[0]

        active = conn.execute("""
            SELECT COUNT(*) FROM employees
            WHERE status = 'Active'
        """).fetchone()[0]

        inactive = total - active

        valid_scans = conn.execute("""
            SELECT COUNT(*) FROM scans
            WHERE scan_status = 'Valid'
            AND substr(scan_time, 1, 10) = ?
        """, (today,)).fetchone()[0]

        invalid_scans = conn.execute("""
            SELECT COUNT(*) FROM scans
            WHERE scan_status IN ('Invalid', 'Inactive')
            AND substr(scan_time, 1, 10) = ?
        """, (today,)).fetchone()[0]

        unique_employees = conn.execute("""
            SELECT COUNT(DISTINCT employee_id)
            FROM scans
            WHERE scan_status = 'Valid'
            AND substr(scan_time, 1, 10) = ?
        """, (today,)).fetchone()[0]

        recent = conn.execute("""
            SELECT *
            FROM scans
            ORDER BY id DESC
            LIMIT 50
        """).fetchall()

        departments = conn.execute("""
            SELECT department, COUNT(*) AS total
            FROM employees
            GROUP BY department
            ORDER BY total DESC
        """).fetchall()

        employees = conn.execute("""
            SELECT *
            FROM employees
            ORDER BY employee_id
        """).fetchall()

    return {
        "total_employees": total,
        "active_employees": active,
        "inactive_employees": inactive,
        "valid_scans": valid_scans,
        "invalid_scans": invalid_scans,
        "unique_employees": unique_employees,
        "recent_scans": [dict(r) for r in recent],
        "departments": [dict(r) for r in departments],
        "employees": [dict(r) for r in employees]
    }


# =====================================================
# EMPLOYEE MANAGEMENT
# =====================================================

@app.post("/employees")
def add_employee(
    employee: EmployeeRequest,
    admin: str = Depends(verify_admin)
):

    employee_id = employee.employee_id.strip().upper()
    employee_name = employee.employee_name.strip()
    department = employee.department.strip()
    status = employee.status.strip()

    if not employee_id or not employee_name:
        raise HTTPException(
            status_code=400,
            detail="Employee ID and name are required"
        )

    if status not in ("Active", "Inactive"):
        raise HTTPException(
            status_code=400,
            detail="Status must be Active or Inactive"
        )

    try:

        with get_db() as conn:

            conn.execute("""
                INSERT INTO employees
                (employee_id, employee_name, department, status)
                VALUES (?, ?, ?, ?)
            """, (
                employee_id,
                employee_name,
                department,
                status
            ))

        return {
            "success": True,
            "message": "Employee added successfully"
        }

    except sqlite3.IntegrityError:

        raise HTTPException(
            status_code=409,
            detail="Employee ID already exists"
        )


# =====================================================
# EMPLOYEE STATUS UPDATE
# =====================================================

@app.put("/employees/{employee_id}/status")
def update_employee_status(
    employee_id: str,
    status: str,
    admin: str = Depends(verify_admin)
):

    if status not in ("Active", "Inactive"):
        raise HTTPException(
            status_code=400,
            detail="Invalid employee status"
        )

    with get_db() as conn:

        cursor = conn.execute("""
            UPDATE employees
            SET status = ?
            WHERE employee_id = ?
        """, (status, employee_id.upper()))

        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Employee not found"
            )

    return {"success": True, "message": "Status updated"}


# =====================================================
# SCAN HISTORY API
# =====================================================

@app.get("/history")
def history(admin: str = Depends(verify_admin)):

    with get_db() as conn:

        records = conn.execute("""
            SELECT *
            FROM scans
            ORDER BY id DESC
        """).fetchall()

    return [dict(r) for r in records]


# =====================================================
# CSV EXPORT
# =====================================================

@app.get("/export")
def export_csv(admin: str = Depends(verify_admin)):

    with get_db() as conn:

        records = conn.execute("""
            SELECT
                employee_id,
                employee_name,
                department,
                scan_status,
                message,
                scan_time
            FROM scans
            ORDER BY id DESC
        """).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Employee ID",
        "Employee Name",
        "Department",
        "Scan Status",
        "Message",
        "Scan Time"
    ])

    for record in records:
        writer.writerow(list(record))

    output.seek(0)

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition":
            "attachment; filename=attendance_history.csv"
        }
    )


# =====================================================
# SCANNER HTML
# =====================================================

SCANNER_HTML = """
<!DOCTYPE html>
<html>
<head>
    <title>Employee QR Scanner</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <script src="https://unpkg.com/html5-qrcode"></script>

    <style>
        body {
            font-family: Arial;
            background: #f1f5f9;
            padding: 20px;
        }

        .container {
            max-width: 650px;
            margin: auto;
            background: white;
            padding: 25px;
            border-radius: 15px;
        }

        button {
            padding: 13px;
            width: 100%;
            margin: 8px 0;
            border: none;
            border-radius: 8px;
            background: #2563eb;
            color: white;
            cursor: pointer;
        }

        #reader { width: 100%; margin-top: 20px; }

        .result {
            padding: 20px;
            margin-top: 20px;
            border-radius: 10px;
            text-align: center;
        }

        .success {
            background: #dcfce7;
            color: #166534;
        }

        .error {
            background: #fee2e2;
            color: #991b1b;
        }

        .waiting {
            background: #f1f5f9;
            color: #475569;
        }

        .employee-name {
            font-size: 25px;
            font-weight: bold;
            margin: 12px 0;
        }
    </style>
</head>

<body>

<div class="container">

    <h1>Employee QR Scanner</h1>

    <button onclick="startScanner()">Start Camera</button>
    <button onclick="stopScanner()">Stop Camera</button>

    <p style="text-align:center">
        <a href="/dashboard">Admin Dashboard</a>
    </p>

    <div id="reader"></div>

    <div class="result waiting" id="result">
        Waiting for QR code...
    </div>

</div>

<script>

let scanner = null;
let lastCode = "";
let lastTime = 0;
let processing = false;
let audioContext = null;

function beep(success) {

    if (!audioContext) return;

    const oscillator = audioContext.createOscillator();
    const gain = audioContext.createGain();

    oscillator.connect(gain);
    gain.connect(audioContext.destination);

    oscillator.frequency.value = success ? 1200 : 400;
    gain.gain.value = 0.15;

    oscillator.start();
    oscillator.stop(audioContext.currentTime + 0.2);
}

function showError(data) {

    const result = document.getElementById("result");
    result.className = "result error";
    result.replaceChildren();

    const title = document.createElement("h2");
    title.textContent = "✕ INVALID / INACTIVE";

    const details = document.createElement("p");
    details.textContent =
        (data.employee_id || "") + " - " + data.message;

    result.append(title, details);
}

async function startScanner() {

    if (scanner) return;

    try {

        audioContext = new (
            window.AudioContext || window.webkitAudioContext
        )();

        await audioContext.resume();

        scanner = new Html5Qrcode("reader");

        await scanner.start(
            { facingMode: "environment" },
            { fps: 10, qrbox: { width: 250, height: 250 } },
            onScanSuccess,
            () => {}
        );

        document.getElementById("result").textContent =
            "Camera started. Show your QR code.";

    } catch (error) {

        scanner = null;
        showError({message: "Camera error: " + error});
    }
}

async function onScanSuccess(decodedText) {

    const now = Date.now();

    if (processing) return;

    if (decodedText === lastCode && now - lastTime < 2000) {
        return;
    }

    processing = true;
    lastCode = decodedText;
    lastTime = now;

    try {

        const response = await fetch("/scan", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({employee_id: decodedText})
        });

        const data = await response.json();

        if (data.success) {

            beep(true);

            const result = document.getElementById("result");
            result.className = "result success";
            result.replaceChildren();

            const title = document.createElement("h2");
            title.textContent = "✓ VALID EMPLOYEE";

            const name = document.createElement("div");
            name.className = "employee-name";
            name.textContent = data.employee_name;

            const details = document.createElement("p");
            details.textContent =
                data.employee_id + " | " + (data.department || "-");

            const time = document.createElement("p");
            time.textContent = data.time;

            result.append(title, name, details, time);

        } else {

            beep(false);
            showError(data);
        }

    } catch (error) {

        beep(false);
        showError({message: "Server connection failed"});

    } finally {

        processing = false;
    }
}

async function stopScanner() {

    if (!scanner) return;

    try {
        await scanner.stop();
        scanner.clear();
    } catch (error) {
        console.log(error);
    }

    scanner = null;

    const result = document.getElementById("result");
    result.className = "result waiting";
    result.textContent = "Scanner stopped.";
}

</script>

</body>
</html>
"""


# =====================================================
# ADMIN DASHBOARD HTML
# =====================================================

DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>

<title>Employee Attendance Dashboard</title>

<meta name="viewport" content="width=device-width, initial-scale=1">

<style>

* { box-sizing: border-box; }

body {
    margin: 0;
    font-family: Arial, sans-serif;
    background: #f4f6fa;
    color: #172033;
}

.sidebar {
    width: 230px;
    background: #111827;
    color: white;
    position: fixed;
    height: 100vh;
    padding: 25px 15px;
}

.brand {
    font-size: 21px;
    font-weight: bold;
    margin-bottom: 35px;
}

.nav {
    display: block;
    padding: 14px;
    margin-bottom: 8px;
    color: #cbd5e1;
    text-decoration: none;
    border-radius: 8px;
}

.nav:hover, .nav.active {
    background: #2563eb;
    color: white;
}

.main {
    margin-left: 230px;
    padding: 28px;
}

.header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 15px;
    margin-bottom: 25px;
}

.header h1 {
    margin: 0;
    font-size: 27px;
}

.muted {
    color: #64748b;
    font-size: 13px;
}

.cards {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 18px;
    margin-bottom: 25px;
}

.card {
    background: white;
    border-radius: 12px;
    padding: 22px;
    box-shadow: 0 3px 12px #00000008;
}

.card-label {
    color: #64748b;
    font-size: 14px;
}

.card-number {
    font-size: 30px;
    font-weight: bold;
    margin-top: 12px;
}

.blue { color: #2563eb; }
.green { color: #16a34a; }
.red { color: #dc2626; }

.panel {
    background: white;
    border-radius: 12px;
    padding: 22px;
    margin-bottom: 22px;
    box-shadow: 0 3px 12px #00000008;
    overflow-x: auto;
}

.panel h2 {
    font-size: 18px;
    margin-top: 0;
}

table {
    width: 100%;
    border-collapse: collapse;
    min-width: 600px;
}

th, td {
    text-align: left;
    padding: 13px 10px;
    border-bottom: 1px solid #e5e7eb;
    font-size: 13px;
}

th { color: #64748b; }

.badge {
    padding: 5px 10px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: bold;
}

.valid, .active {
    background: #dcfce7;
    color: #166534;
}

.invalid, .inactive {
    background: #fee2e2;
    color: #991b1b;
}

button {
    border: 0;
    border-radius: 7px;
    padding: 10px 15px;
    cursor: pointer;
    background: #2563eb;
    color: white;
}

button.secondary { background: #475569; }

input, select {
    padding: 11px;
    border: 1px solid #d1d5db;
    border-radius: 7px;
    margin: 5px;
    min-width: 140px;
}

.form-row {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
}

.department-row {
    padding: 12px 0;
    border-bottom: 1px solid #eee;
    display: flex;
    justify-content: space-between;
}

@media(max-width: 850px) {
    .sidebar {
        position: static;
        width: 100%;
        height: auto;
    }

    .main { margin-left: 0; padding: 15px; }

    .cards { grid-template-columns: repeat(2, 1fr); }
}

@media(max-width: 500px) {
    .cards { grid-template-columns: 1fr; }
}

</style>

</head>

<body>

<div class="sidebar">

    <div class="brand">EMPLOYEE PORTAL</div>

    <a class="nav active" href="/dashboard">Dashboard</a>
    <a class="nav" href="/">QR Scanner</a>
    <a class="nav" href="#employees">Employees</a>
    <a class="nav" href="#activity">Scan Activity</a>

    <p class="muted" style="color:#94a3b8;margin-top:40px">
        Attendance Management
    </p>

</div>


<div class="main">

    <div class="header">

        <div>
            <h1>Attendance Dashboard</h1>
            <p class="muted" id="today"></p>
        </div>

        <div>
            <button onclick="loadDashboard()">Refresh</button>
            <button onclick="location.href='/export'" class="secondary">
                Export CSV
            </button>
        </div>

    </div>


    <div class="cards">

        <div class="card">
            <div class="card-label">Total Employees</div>
            <div class="card-number blue" id="total">0</div>
        </div>

        <div class="card">
            <div class="card-label">Active Employees</div>
            <div class="card-number green" id="active">0</div>
        </div>

        <div class="card">
            <div class="card-label">Inactive Employees</div>
            <div class="card-number red" id="inactive">0</div>
        </div>

        <div class="card">
            <div class="card-label">Valid Scans Today</div>
            <div class="card-number green" id="valid">0</div>
        </div>

        <div class="card">
            <div class="card-label">Invalid / Inactive Scans</div>
            <div class="card-number red" id="invalid">0</div>
        </div>

        <div class="card">
            <div class="card-label">Unique Employees Scanned</div>
            <div class="card-number blue" id="unique">0</div>
        </div>

    </div>


    <div class="panel" id="employees">

        <h2>Employee Management</h2>

        <form class="form-row" id="employeeForm">

            <input id="empId" placeholder="Employee ID" required>

            <input id="empName" placeholder="Employee Name" required>

            <input id="empDept" placeholder="Department">

            <select id="empStatus">
                <option>Active</option>
                <option>Inactive</option>
            </select>

            <button type="submit">Add Employee</button>

        </form>

        <p id="employeeMessage" class="muted"></p>

        <input
            id="searchEmployee"
            placeholder="Search employee..."
            oninput="renderEmployees()"
        >

        <table>

            <thead>
                <tr>
                    <th>Employee ID</th>
                    <th>Name</th>
                    <th>Department</th>
                    <th>Status</th>
                    <th>Action</th>
                </tr>
            </thead>

            <tbody id="employeeTable"></tbody>

        </table>

    </div>


    <div class="panel">

        <h2>Department Summary</h2>

        <div id="departments"></div>

    </div>


    <div class="panel" id="activity">

        <h2>Recent Scanning Activity</h2>

        <table>

            <thead>
                <tr>
                    <th>Employee ID</th>
                    <th>Name</th>
                    <th>Department</th>
                    <th>Status</th>
                    <th>Message</th>
                    <th>Time</th>
                </tr>
            </thead>

            <tbody id="scanTable"></tbody>

        </table>

    </div>

    <p class="muted" id="lastUpdated"></p>

</div>


<script>

let dashboardData = null;

function safeText(value) {
    return value == null ? "" : String(value);
}

function addCell(row, value) {

    const cell = document.createElement("td");
    cell.textContent = safeText(value);
    row.appendChild(cell);

    return cell;
}


async function loadDashboard() {

    try {

        const response = await fetch("/api/dashboard");

        if (!response.ok) {
            throw new Error("Dashboard data could not be loaded");
        }

        dashboardData = await response.json();

        document.getElementById("total").textContent =
            dashboardData.total_employees;

        document.getElementById("active").textContent =
            dashboardData.active_employees;

        document.getElementById("inactive").textContent =
            dashboardData.inactive_employees;

        document.getElementById("valid").textContent =
            dashboardData.valid_scans;

        document.getElementById("invalid").textContent =
            dashboardData.invalid_scans;

        document.getElementById("unique").textContent =
            dashboardData.unique_employees;

        renderEmployees();
        renderScans();
        renderDepartments();

        document.getElementById("lastUpdated").textContent =
            "Last updated: " + new Date().toLocaleTimeString();

    } catch (error) {

        document.getElementById("lastUpdated").textContent =
            error.message;
    }
}


function renderEmployees() {

    if (!dashboardData) return;

    const search = document
        .getElementById("searchEmployee")
        .value.toLowerCase();

    const table = document.getElementById("employeeTable");
    table.replaceChildren();

    dashboardData.employees
        .filter(e =>
            (e.employee_id + " " + e.employee_name + " " +
            (e.department || "")).toLowerCase().includes(search)
        )
        .forEach(employee => {

            const row = document.createElement("tr");

            addCell(row, employee.employee_id);
            addCell(row, employee.employee_name);
            addCell(row, employee.department);

            const statusCell = document.createElement("td");
            const badge = document.createElement("span");

            badge.className = "badge " +
                (employee.status === "Active" ? "active" : "inactive");

            badge.textContent = employee.status;
            statusCell.appendChild(badge);
            row.appendChild(statusCell);

            const actionCell = document.createElement("td");
            const button = document.createElement("button");

            button.textContent =
                employee.status === "Active" ? "Deactivate" : "Activate";

            button.className = "secondary";

            button.onclick = () =>
                updateStatus(
                    employee.employee_id,
                    employee.status === "Active" ? "Inactive" : "Active"
                );

            actionCell.appendChild(button);
            row.appendChild(actionCell);

            table.appendChild(row);
        });
}


function renderScans() {

    const table = document.getElementById("scanTable");
    table.replaceChildren();

    dashboardData.recent_scans.forEach(scan => {

        const row = document.createElement("tr");

        addCell(row, scan.employee_id);
        addCell(row, scan.employee_name || "-");
        addCell(row, scan.department || "-");

        const statusCell = document.createElement("td");
        const badge = document.createElement("span");

        badge.className = "badge " +
            (scan.scan_status === "Valid" ? "valid" : "invalid");

        badge.textContent = scan.scan_status;

        statusCell.appendChild(badge);
        row.appendChild(statusCell);

        addCell(row, scan.message);
        addCell(row, scan.scan_time);

        table.appendChild(row);
    });
}


function renderDepartments() {

    const container = document.getElementById("departments");
    container.replaceChildren();

    dashboardData.departments.forEach(dept => {

        const row = document.createElement("div");
        row.className = "department-row";

        const name = document.createElement("span");
        name.textContent = dept.department || "Unassigned";

        const total = document.createElement("strong");
        total.textContent = dept.total + " employees";

        row.append(name, total);
        container.appendChild(row);
    });
}


async function updateStatus(employeeId, status) {

    try {

        const response = await fetch(
            "/employees/" + encodeURIComponent(employeeId) +
            "/status?status=" + encodeURIComponent(status),
            { method: "PUT" }
        );

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || "Update failed");
        }

        await loadDashboard();

    } catch (error) {

        alert(error.message);
    }
}


document.getElementById("employeeForm").addEventListener(
    "submit",
    async function(event) {

        event.preventDefault();

        const employee = {
            employee_id: document.getElementById("empId").value,
            employee_name: document.getElementById("empName").value,
            department: document.getElementById("empDept").value || "General",
            status: document.getElementById("empStatus").value
        };

        try {

            const response = await fetch("/employees", {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify(employee)
            });

            const data = await response.json();

            if (!response.ok) {
                throw new Error(data.detail || "Could not add employee");
            }

            document.getElementById("employeeMessage").textContent =
                "Employee added successfully!";

            this.reset();

            await loadDashboard();

        } catch (error) {

            document.getElementById("employeeMessage").textContent =
                error.message;
        }
    }
);


document.getElementById("today").textContent =
    "Date: " + new Date().toLocaleDateString();

loadDashboard();

// Refresh dashboard every 5 seconds
setInterval(loadDashboard, 5000);

</script>

</body>
</html>
"""
