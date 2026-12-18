(function () {
    const root = document.getElementById("assessment-app");
    if (!root) return;

    const skillId = root.dataset.skillId;
    let remaining = parseInt(root.dataset.durationSeconds || "600", 10);
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

    const timerEl = document.getElementById("timer-display");
    const warningBanner = document.getElementById("proctor-warning");
    const resultBox = document.getElementById("assessment-result");
    const form = document.getElementById("assessment-form");
    const webcamBtn = document.getElementById("webcam-opt-in-btn");
    const webcamStatus = document.getElementById("webcam-status");
    const webcamVideo = document.getElementById("webcam-preview");

    let submitted = false;
    let webcamStream = null;
    let faceTimer = null;

    function showWarning(text) {
        if (!warningBanner || !text) return;
        warningBanner.textContent = text;
        warningBanner.classList.remove("hidden");
    }

    function formatTime(secs) {
        const m = Math.floor(secs / 60);
        const s = secs % 60;
        return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    }

    async function postJson(url, payload) {
        const resp = await fetch(url, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken,
            },
            body: JSON.stringify(payload),
        });
        return resp.json();
    }

    async function submitAttempt(skipped) {
        if (submitted) return;
        submitted = true;
        if (faceTimer) clearInterval(faceTimer);
        if (webcamStream) {
            webcamStream.getTracks().forEach((t) => t.stop());
        }

        const mcqAnswers = {};
        document.querySelectorAll('input[type="radio"]:checked').forEach((el) => {
            mcqAnswers[el.name] = parseInt(el.value, 10);
        });
        const codingAnswer = document.getElementById("coding_answer")?.value || "";

        const data = await postJson(`/api/assessments/${skillId}/submit`, {
            mcq_answers: mcqAnswers,
            coding_answer: codingAnswer,
            skipped: Boolean(skipped),
        });

        if (resultBox) {
            resultBox.classList.remove("hidden");
            const badge = data.accepted
                ? "Accepted — Skill status updated!"
                : "Not accepted (no penalty; you can retry anytime).";
            resultBox.textContent = `${badge} Score: ${data.score}/100. ${data.coding_reason || ""}`;
        }
    }

    const countdown = setInterval(() => {
        if (submitted) {
            clearInterval(countdown);
            return;
        }
        remaining = Math.max(0, remaining - 1);
        if (timerEl) timerEl.textContent = formatTime(remaining);
        if (remaining === 0) {
            clearInterval(countdown);
            submitAttempt(false);
        }
    }, 1000);

    document.addEventListener("visibilitychange", async () => {
        if (submitted || !document.hidden) return;
        try {
            const res = await postJson(`/api/assessments/${skillId}/event`, {
                event_type: "tab_change",
            });
            if (res.warning) showWarning(res.warning);
            if (res.should_skip) {
                await submitAttempt(true);
            }
        } catch (_err) {
            // Ignore transient network errors during unload
        }
    });

    if (webcamBtn) {
        webcamBtn.addEventListener("click", async () => {
            const consentBox = document.getElementById("webcam-consent-checkbox");
            if (consentBox && !consentBox.checked) {
                if (webcamStatus) webcamStatus.textContent = "Please check the consent box before enabling webcam checking.";
                return;
            }
            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
                if (webcamStatus) webcamStatus.textContent = "Webcam API unavailable in this browser.";
                return;
            }
            try {
                webcamStream = await navigator.mediaDevices.getUserMedia({ video: true });
                if (webcamVideo) {
                    webcamVideo.srcObject = webcamStream;
                    webcamVideo.classList.remove("hidden");
                }
                await postJson(`/api/assessments/${skillId}/event`, {
                    event_type: "webcam_opt_in",
                    value: true,
                });
                if (webcamStatus) {
                    webcamStatus.textContent = "Optional webcam face-count active (no video stored).";
                }

                const detector = "FaceDetector" in window ? new window.FaceDetector() : null;
                faceTimer = setInterval(async () => {
                    if (submitted) return;
                    let faceCount = 1;
                    if (detector && webcamVideo && webcamVideo.readyState >= 2) {
                        try {
                            const faces = await detector.detect(webcamVideo);
                            faceCount = faces.length;
                        } catch (_e) {
                            faceCount = 1;
                        }
                    }
                    const res = await postJson(`/api/assessments/${skillId}/event`, {
                        event_type: "face_count",
                        value: faceCount,
                    });
                    if (res.warning) showWarning(res.warning);
                }, 5000);
            } catch (_err) {
                if (webcamStatus) webcamStatus.textContent = "Webcam permission declined; continuing without webcam.";
            }
        });
    }

    const codingInput = document.getElementById("coding_answer");
    if (codingInput) {
        codingInput.addEventListener("keydown", (e) => {
            if (e.key === "Tab") {
                e.preventDefault();
                const start = codingInput.selectionStart;
                const end = codingInput.selectionEnd;
                codingInput.value =
                    codingInput.value.substring(0, start) +
                    "    " +
                    codingInput.value.substring(end);
                codingInput.selectionStart = codingInput.selectionEnd = start + 4;
            }
        });
    }

    if (form) {
        form.addEventListener("submit", async (e) => {
            e.preventDefault();
            await submitAttempt(false);
        });
    }
})();
