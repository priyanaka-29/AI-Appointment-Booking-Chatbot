
const API_BASE_URL = "http://127.0.0.1:8010";

const totalElement = document.getElementById("totalAppointments");
const pendingElement = document.getElementById("pendingAppointments");
const confirmedElement = document.getElementById("confirmedAppointments");
const cancelledElement = document.getElementById("cancelledAppointments");

const tableBody = document.getElementById("appointmentsTable");
const refreshButton = document.getElementById("refreshButton");
const messageElement = document.getElementById("message");

function showMessage(message, isError = false) {
    messageElement.textContent = message;
    messageElement.style.color = isError ? "#ff6b6b" : "#22c55e";
}

// Normalize status values
function normalizeStatus(status) {
    const value = String(status || "").toLowerCase();

    if (value === "confirmed" || value === "booked") {
        return "Confirmed";
    }

    if (value === "cancelled" || value === "canceled") {
        return "Cancelled";
    }

    return "Pending";
}

// Update dashboard statistics
function updateStatistics(appointments) {
    const pending = appointments.filter(
        item => normalizeStatus(item.status) === "Pending"
    ).length;

    const confirmed = appointments.filter(
        item => normalizeStatus(item.status) === "Confirmed"
    ).length;

    const cancelled = appointments.filter(
        item => normalizeStatus(item.status) === "Cancelled"
    ).length;

    totalElement.textContent = appointments.length;
    pendingElement.textContent = pending;
    confirmedElement.textContent = confirmed;
    cancelledElement.textContent = cancelled;
}

// Display appointments
function displayAppointments(appointments) {
    tableBody.innerHTML = "";

    if (!Array.isArray(appointments) || appointments.length === 0) {
        tableBody.innerHTML = `
            <tr>
                <td colspan="7">No appointments found.</td>
            </tr>
        `;
        return;
    }

    appointments.forEach(appointment => {
        const status = normalizeStatus(appointment.status);
        const row = document.createElement("tr");

        const values = [
            appointment.id,
            appointment.customer_name,
            appointment.phone_number,
            appointment.appointment_date,
            appointment.appointment_time
        ];

        values.forEach(value => {
            const cell = document.createElement("td");
            cell.textContent = value ?? "-";
            row.appendChild(cell);
        });

        // Status badge
        const statusCell = document.createElement("td");
        const statusBadge = document.createElement("span");

        statusBadge.className = `status status-${status.toLowerCase()}`;
        statusBadge.textContent = status;

        statusCell.appendChild(statusBadge);
        row.appendChild(statusCell);

        // Action dropdown
        const actionCell = document.createElement("td");
        const select = document.createElement("select");

        select.className = "action-select";

        ["Pending", "Confirmed", "Cancelled"].forEach(optionValue => {
            const option = document.createElement("option");
            option.value = optionValue;
            option.textContent = optionValue;
            select.appendChild(option);
        });

        select.value = status;

        select.addEventListener("change", async () => {
            await updateAppointmentStatus(
                appointment.id,
                select.value,
                select
            );
        });

        actionCell.appendChild(select);
        row.appendChild(actionCell);

        tableBody.appendChild(row);
    });
}

// Load appointments
async function loadAppointments() {
    tableBody.innerHTML = `
        <tr>
            <td colspan="7">Loading appointments...</td>
        </tr>
    `;

    showMessage("");

    try {
        const response = await fetch(`${API_BASE_URL}/appointments`);

        if (!response.ok) {
            const errorData = await response.json().catch(() => ({}));
            throw new Error(
                errorData.detail || `Server error: ${response.status}`
            );
        }

        const appointments = await response.json();

        displayAppointments(appointments);
        updateStatistics(appointments);

    } catch (error) {
        console.error("Load appointments error:", error);

        tableBody.innerHTML = `
            <tr>
                <td colspan="7">
                    Unable to load appointments. Please check the backend.
                </td>
            </tr>
        `;

        showMessage(error.message, true);
    }
}

// Update appointment status
async function updateAppointmentStatus(id, newStatus, selectElement) {
    selectElement.disabled = true;

    try {
        const response = await fetch(
            `${API_BASE_URL}/appointments/${id}`,
            {
                method: "PATCH",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    status: newStatus
                })
            }
        );

        const result = await response.json().catch(() => ({}));

        if (!response.ok) {
            throw new Error(
                result.detail || `Update failed: ${response.status}`
            );
        }

        showMessage("Appointment status updated successfully!");

        await loadAppointments();

    } catch (error) {
        console.error("Update status error:", error);

        showMessage(
            "Unable to update appointment: " + error.message,
            true
        );

        await loadAppointments();

    } finally {
        selectElement.disabled = false;
    }
}

// Refresh button
refreshButton.addEventListener("click", loadAppointments);

// Initial load
loadAppointments();
