const uploadForm = document.getElementById("uploadForm");
const uploadButton = document.getElementById("uploadButton");
const deleteSelected = document.getElementById("deleteSelected");
const deleteAll = document.getElementById("deleteAll");
const deleteRecords = document.getElementById("deleteRecords");
const selectPage = document.getElementById("selectPage");
for (const id of ["boardFilter", "subjectFilter"]) {
    const filter = document.getElementById(id);
    filter.addEventListener("change", () => filter.form.requestSubmit());
}
const checks = Array.from(document.querySelectorAll(".question-select"));
const selectionCount = document.getElementById("selectionCount");
const adminStatus = document.getElementById("adminStatus");
const busyStatus = document.getElementById("busyStatus");
const busyMessage = document.getElementById("busyMessage");
const statusKey = "assessment_admin_status";
let busy = false;

function selectedQuestions() {
    return checks.filter(input => input.checked).map(input => input.value);
}

function updateSelection() {
    const count = selectedQuestions().length;
    if (selectPage) {
        selectPage.checked = count === checks.length;
        selectPage.indeterminate = count > 0 && count < checks.length;
    }
    selectionCount.textContent = count ? `${count} selected` : "";
    deleteSelected.disabled = busy || count === 0;
}

function showStatus(message, type) {
    adminStatus.textContent = message;
    adminStatus.className = `alert ${type}`;
}

function setBusy(active, message = "") {
    busy = active;
    uploadButton.disabled = active;
    deleteAll.disabled = active;
    deleteRecords.disabled = active;
    busyMessage.textContent = message;
    busyStatus.hidden = !active;
    updateSelection();
}

async function runAdminAction(url, body, message, resultMessage, headers = {}) {
    if (busy) return;
    adminStatus.className = "alert";
    setBusy(true, message);
    try {
        const response = await fetch(url, {
            method: "POST",
            headers: {"X-Admin-Action": "1", ...headers},
            body,
        });
        const result = await response.json();
        if (!response.ok) {
            throw new Error(typeof result.detail === "string" ? result.detail : "The change could not be saved.");
        }
        sessionStorage.setItem(statusKey, resultMessage(result));
        window.location.reload();
    } catch (error) {
        showStatus(error.message, "error");
        setBusy(false);
    }
}

uploadForm.addEventListener("submit", event => {
    event.preventDefault();
    runAdminAction("/admin/questions/upload", new FormData(uploadForm), "Uploading questions...",
        ({added}) => `Added ${added} question(s).`);
});

selectPage?.addEventListener("change", () => {
    checks.forEach(input => { input.checked = selectPage.checked; });
    updateSelection();
});
checks.forEach(input => input.addEventListener("change", updateSelection));

deleteSelected.addEventListener("click", () => {
    const qids = selectedQuestions();
    if (!qids.length || !window.confirm(`Delete the ${qids.length} selected question(s)?`)) return;
    runAdminAction("/admin/questions/delete", JSON.stringify({qids}), "Deleting selected questions...",
        ({deleted}) => `Deleted ${deleted} question(s).`, {"Content-Type": "application/json"});
});

deleteAll.addEventListener("click", () => {
    if (!window.confirm("Delete every question in the question bank, including questions outside the current search?")) return;
    runAdminAction("/admin/questions/delete-all", null, "Deleting all questions...",
        ({deleted}) => `Deleted ${deleted} question(s).`);
});

deleteRecords.addEventListener("click", () => {
    if (!window.confirm("Permanently delete all registrations and test submissions?")) return;
    runAdminAction("/admin/records/delete-all", null, "Deleting registrations and test submissions...",
        ({registrations_deleted, testsubmissions_deleted}) =>
            `Deleted ${registrations_deleted} registration(s) and ${testsubmissions_deleted} test submission(s).`);
});

const previousStatus = sessionStorage.getItem(statusKey);
if (previousStatus) {
    showStatus(previousStatus, "success");
    sessionStorage.removeItem(statusKey);
}
updateSelection();

const passwordForm = document.getElementById("passwordForm");
const passwordButton = document.getElementById("passwordButton");
const passwordStatus = document.getElementById("passwordStatus");

passwordForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (passwordButton.disabled) return;
    passwordButton.disabled = true;
    passwordStatus.className = "alert";
    try {
        const response = await fetch(passwordForm.action, {
            method: "POST",
            headers: {"X-Admin-Action": "1"},
            body: new FormData(passwordForm),
        });
        const result = await response.json();
        if (!response.ok) {
            throw new Error(typeof result.detail === "string" ? result.detail : "Could not change the password.");
        }
        passwordForm.reset();
        sessionStorage.setItem(statusKey, result.message);
        window.location.assign("/admin");
    } catch (error) {
        passwordStatus.textContent = error.message;
        passwordStatus.className = "alert error";
        passwordButton.disabled = false;
    }
});
