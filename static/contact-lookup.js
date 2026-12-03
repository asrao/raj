const contactForm = document.getElementById("contactForm");
const lookupNumber = document.getElementById("lookupNumber");
const continueButton = document.getElementById("continueButton");
const contactError = document.getElementById("contactError");
let lookingUp = false;
const validNumber = /^[0-9]{10}$/;

function updateContactForm() {
    lookupNumber.value = lookupNumber.value.replace(/[^0-9]/g, "").slice(0, 10);
    continueButton.disabled = lookingUp || !validNumber.test(lookupNumber.value);
}
lookupNumber.addEventListener("input", updateContactForm);
lookupNumber.addEventListener("change", updateContactForm);
window.addEventListener("pageshow", () => {
    lookingUp = false;
    lookupNumber.readOnly = false;
    updateContactForm();
});
updateContactForm();

contactForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (lookingUp || !validNumber.test(lookupNumber.value)) return;
    lookingUp = true;
    continueButton.disabled = true;
    lookupNumber.readOnly = true;
    contactError.hidden = true;
    const contact_number = lookupNumber.value;
    try {
        const saved = JSON.parse(sessionStorage.getItem("mcq_test_state"));
        const response = await fetch(contactForm.action, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({contact_number, token: saved?.challengeToken ?? null}),
        });
        if (!response.ok) throw new Error("Could not check the contact number. Please try again.");
        const result = await response.json();
        if (result.registered) {
            sessionStorage.removeItem("mcq_registration_contact");
            sessionStorage.setItem("mcq_test_state", JSON.stringify({
                student: {board: result.board}, challengeToken: result.token, lookupSession: true, fromHomepage: true,
            }));
            window.location.href = "/test";
        } else {
            sessionStorage.setItem("mcq_registration_contact", contact_number);
            window.location.href = "/register.html";
        }
    } catch (error) {
        contactError.textContent = error.message;
        contactError.hidden = false;
        lookingUp = false;
        lookupNumber.readOnly = false;
        updateContactForm();
    }
});
