document.querySelectorAll("[data-share-challenge]").forEach(link => {
    const label = link.textContent;
    let resetTimer;

    function showFeedback(message) {
        link.textContent = message;
        clearTimeout(resetTimer);
        resetTimer = setTimeout(() => { link.textContent = label; }, 3000);
    }

    link.addEventListener("click", async event => {
        event.preventDefault();
        if (!["http:", "https:"].includes(window.location.protocol)) {
            showFeedback("Open the hosted page to share");
            return;
        }

        const url = link.href;
        if (typeof navigator.share === "function") {
            try {
                const brand = document.querySelector(".challenge-brand")?.textContent.trim();
                await navigator.share({title: brand ? `${brand} MCQ Challenge` : "MCQ Challenge", url});
                return;
            } catch (error) {
                if (error.name === "AbortError") return;
            }
        }

        try {
            await navigator.clipboard.writeText(url);
            showFeedback("Link copied");
        } catch {
            window.prompt("Copy this link to share with friends:", url);
        }
    });
});

const challengeShare = document.getElementById("challengeShare");
if (challengeShare && ["http:", "https:"].includes(window.location.protocol)) {
    const homepage = new URL("/", window.location.href).href;
    const whatsapp = new URL("https://wa.me/");
    whatsapp.searchParams.set("text", homepage);
    const facebook = new URL("https://www.facebook.com/sharer/sharer.php");
    facebook.searchParams.set("u", homepage);

    for (const [id, destination] of [["shareWhatsApp", whatsapp], ["shareFacebook", facebook]]) {
        const link = document.getElementById(id);
        link.href = destination.href;
        link.hidden = false;
    }
    document.getElementById("shareUnavailable").hidden = true;

    challengeShare.addEventListener("keydown", event => {
        if (event.key === "Escape" && challengeShare.open) {
            challengeShare.open = false;
            challengeShare.querySelector("summary").focus();
        }
    });
}
