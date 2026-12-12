
// =====================================================
// APPOINTMENT VOICE ASSISTANT
// Frontend + FastAPI + Dialogflow CX
// =====================================================

// -------------------- DOM ELEMENTS --------------------

const chatMessages = document.getElementById("chatMessages");
const micButton = document.getElementById("micButton");
const statusText = document.getElementById("statusText");
const statusIndicator = document.getElementById("statusIndicator");
const statusMessage = document.getElementById("statusMessage");
const assistantAvatar = document.getElementById("assistantAvatar");
const waveform = document.getElementById("waveform");
const liveTranscriptText = document.getElementById("liveTranscriptText");
const voiceHint = document.getElementById("voiceHint");
const micInstruction = document.getElementById("micInstruction");

const API_URL = "http://127.0.0.1:8010/chat";

const SILENCE_DELAY = 1800;
const RESTART_DELAY = 600;

// -------------------- SESSION MANAGEMENT --------------------

function createSessionId() {
    if (window.crypto && window.crypto.randomUUID) {
        return window.crypto.randomUUID();
    }

    return "appointment-" +
        Date.now() + "-" +
        Math.random().toString(36).slice(2);
}

let sessionId = sessionStorage.getItem("appointment_session_id");

if (!sessionId) {
    sessionId = createSessionId();
    sessionStorage.setItem("appointment_session_id", sessionId);
}

console.log("Appointment session:", sessionId);

// -------------------- APPLICATION STATE --------------------

let isSending = false;
let isSpeaking = false;
let isListening = false;
let recognitionActive = false;

let autoListenEnabled = true;
let hasStartedConversation = false;
let finalizingRecognition = false;

let finalTranscript = "";
let interimTranscript = "";

let silenceTimer = null;
let restartTimer = null;

// -------------------- SPEECH RECOGNITION --------------------

const SpeechRecognitionAPI =
    window.SpeechRecognition ||
    window.webkitSpeechRecognition;

let recognition = null;

if (SpeechRecognitionAPI) {
    recognition = new SpeechRecognitionAPI();

    recognition.lang = "en-IN";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
} else {
    console.error("Speech Recognition is not supported.");
}

// -------------------- STATUS MANAGEMENT --------------------

function updateStatus(message, status = "idle") {

    // Do not replace the complete statusText content.
    // Doing so would remove the status indicator element.

    if (statusMessage) {
        statusMessage.textContent = message;
    }

    if (statusIndicator) {
        statusIndicator.className = "";
        statusIndicator.classList.add(status);
    }

    assistantAvatar?.classList.remove(
        "listening",
        "ai-speaking"
    );

    waveform?.classList.remove(
        "active",
        "listening",
        "ai-speaking"
    );

    if (status === "human") {

        assistantAvatar?.classList.add("listening");
        waveform?.classList.add("active", "listening");

        if (voiceHint) {
            voiceHint.textContent = "I'm listening to you...";
        }

        if (micInstruction) {
            micInstruction.textContent =
                "Speak naturally. I will detect when you finish.";
        }

    } else if (status === "ai") {

        assistantAvatar?.classList.add("ai-speaking");
        waveform?.classList.add("active", "ai-speaking");

        if (voiceHint) {
            voiceHint.textContent = "Your assistant is responding...";
        }

        if (micInstruction) {
            micInstruction.textContent = "AI is speaking";
        }

    } else if (status === "processing") {

        if (voiceHint) {
            voiceHint.textContent = "Please wait...";
        }

        if (micInstruction) {
            micInstruction.textContent = "Processing your request...";
        }

    } else if (status === "error") {

        if (voiceHint) {
            voiceHint.textContent =
                "Please check the microphone and try again.";
        }

        if (micInstruction) {
            micInstruction.textContent = "Microphone needs attention";
        }

    } else {

        if (voiceHint) {
            voiceHint.textContent =
                "Speak naturally. I'm here to help you.";
        }

        if (micInstruction) {
            micInstruction.textContent =
                "Listening starts automatically";
        }
    }

    if (micButton) {
        micButton.classList.toggle(
            "listening",
            status === "human"
        );

        micButton.setAttribute(
            "aria-label",
            status === "human"
                ? "Stop listening"
                : "Start listening"
        );
    }
}

// -------------------- CHAT TRANSCRIPT --------------------

function addMessage(message, sender) {

    if (!chatMessages || !message) return;

    const messageDiv = document.createElement("div");

    messageDiv.classList.add("transcript-entry", sender);

    const speaker = document.createElement("span");

    speaker.classList.add("speaker-label");

    speaker.textContent =
        sender === "user" ? "USER" : "AI ASSISTANT";

    const messageText = document.createElement("p");

    messageText.textContent = message;

    messageDiv.appendChild(speaker);
    messageDiv.appendChild(messageText);

    chatMessages.appendChild(messageDiv);

    chatMessages.scrollTop = chatMessages.scrollHeight;
}

// -------------------- TRANSCRIPT DISPLAY --------------------

function updateLiveTranscript() {

    if (!liveTranscriptText) return;

    const currentText = [
        finalTranscript.trim(),
        interimTranscript.trim()
    ].filter(Boolean).join(" ");

    liveTranscriptText.textContent =
        currentText || "Your speech will appear here...";
}

function clearSpeechTimers() {

    if (silenceTimer) {
        clearTimeout(silenceTimer);
        silenceTimer = null;
    }

    if (restartTimer) {
        clearTimeout(restartTimer);
        restartTimer = null;
    }
}

// -------------------- PHONE NUMBER NORMALIZATION --------------------

function normalizePhoneMessage(message) {

    const originalText = String(message || "").trim();

    if (!originalText) return originalText;

    const digits = originalText.replace(/\D/g, "");

    const hasPhoneContext =
        /\b(mobile|phone|contact|number|cell|telephone)\b|\bcall me\b/i
            .test(originalText);

    const isPhoneOnly = /^[+\d\s().-]+$/.test(originalText);

    if (!hasPhoneContext && !isPhoneOnly) {
        return originalText;
    }

    if (digits.length === 12 && digits.startsWith("91")) {

        const mobileNumber = digits.slice(2);

        if (/^[6-9]\d{9}$/.test(mobileNumber)) {
            return mobileNumber;
        }
    }

    if (
        digits.length === 10 &&
        /^[6-9]\d{9}$/.test(digits)
    ) {
        return digits;
    }

    return originalText;
}

// -------------------- BACKEND RESPONSE EXTRACTION --------------------

function extractAssistantText(data) {

    if (!data) return "";

    if (typeof data === "string") {
        return data;
    }

    const possibleFields = [
        "response",
        "reply",
        "bot_reply",
        "botReply",
        "fulfillment_text",
        "fulfillmentText",
        "text",
        "answer",
        "message"
    ];

    for (const field of possibleFields) {
        if (
            typeof data[field] === "string" &&
            data[field].trim()
        ) {
            return data[field].trim();
        }
    }

    const messages =
        data.messages ||
        data.responseMessages ||
        data.response_messages ||
        data.fulfillment_messages;

    if (Array.isArray(messages)) {

        const messageTexts = messages.map(item => {

            if (typeof item === "string") {
                return item;
            }

            if (item.text && Array.isArray(item.text.text)) {
                return item.text.text.join(" ");
            }

            if (typeof item.text === "string") {
                return item.text;
            }

            return "";

        }).filter(Boolean);

        if (messageTexts.length) {
            return messageTexts.join("\n");
        }
    }

    if (data.data) {
        return extractAssistantText(data.data);
    }

    if (data.queryResult) {
        return extractAssistantText(data.queryResult);
    }

    return "";
}

// -------------------- SPEECH RECOGNITION EVENTS --------------------

function resetSilenceTimer() {
    if (silenceTimer) {
        clearTimeout(silenceTimer);
    }

    silenceTimer = setTimeout(() => {
        if (
            !isSending &&
            !isSpeaking &&
            (finalTranscript.trim() || interimTranscript.trim())
        ) {
            finalizeUserSpeech();
        }
    }, SILENCE_DELAY);
}

if (recognition) {

    recognition.onstart = function () {

        recognitionActive = true;
        isListening = true;

        updateStatus("Listening...", "human");
    };

    recognition.onresult = function (event) {

        if (isSending || isSpeaking) return;

        interimTranscript = "";

        for (
            let i = event.resultIndex;
            i < event.results.length;
            i++
        ) {

            const transcript =
                event.results[i][0].transcript;

            if (event.results[i].isFinal) {
                finalTranscript += transcript + " ";
            } else {
                interimTranscript += transcript;
            }
        }

        updateLiveTranscript();

        if (
            finalTranscript.trim() ||
            interimTranscript.trim()
        ) {
            resetSilenceTimer();
        }
    };

    recognition.onerror = function (event) {

        console.error("Speech recognition error:", event.error);

        if (event.error === "not-allowed") {

            autoListenEnabled = false;

            updateStatus(
                "Microphone permission denied",
                "error"
            );

            return;
        }

        if (event.error === "audio-capture") {

            updateStatus(
                "Microphone not available",
                "error"
            );

            return;
        }

        if (event.error !== "aborted" && event.error !== "no-speech") {
            updateStatus("Speech recognition error", "error");
        }
    };

    recognition.onend = function () {

        recognitionActive = false;
        isListening = false;

        // If silence detection stopped recognition,
        // send the complete captured sentence now.

        if (finalizingRecognition) {

            finalizingRecognition = false;

            const message = [
                finalTranscript.trim(),
                interimTranscript.trim()
            ].filter(Boolean).join(" ").trim();

            finalTranscript = "";
            interimTranscript = "";

            updateLiveTranscript();

            if (message) {
                sendMessage(message);
            }

            return;
        }

        // Restart only after the assistant finishes responding.

        if (
            autoListenEnabled &&
            hasStartedConversation &&
            !isSending &&
            !isSpeaking
        ) {

            clearTimeout(restartTimer);

            restartTimer = setTimeout(() => {
                startListening();
            }, RESTART_DELAY);
        }
    };
}

// -------------------- START LISTENING --------------------

function startListening() {

    if (!recognition) {

        updateStatus(
            "Speech recognition is not supported in this browser",
            "error"
        );

        return;
    }

    if (
        recognitionActive ||
        isSending ||
        isSpeaking
    ) {
        return;
    }

    clearSpeechTimers();

    finalTranscript = "";
    interimTranscript = "";

    updateLiveTranscript();

    autoListenEnabled = true;

    try {
        recognition.start();
    } catch (error) {
        console.warn("Recognition start:", error.message);
    }
}

// -------------------- STOP LISTENING --------------------

function stopListening() {

    autoListenEnabled = false;
    finalizingRecognition = false;

    clearSpeechTimers();

    finalTranscript = "";
    interimTranscript = "";

    updateLiveTranscript();

    if (recognition && recognitionActive) {
        try {
            recognition.stop();
        } catch (error) {
            console.warn("Recognition stop:", error.message);
        }
    }

    recognitionActive = false;
    isListening = false;

    updateStatus("Microphone stopped", "idle");
}

// -------------------- FINALIZE USER SPEECH --------------------

function finalizeUserSpeech() {
    if (isSending || isSpeaking || finalizingRecognition) {
        return;
    }

    // Prefer complete final speech; use interim only as fallback.
    const userMessage = (
        finalTranscript.trim() ||
        interimTranscript.trim()
    );

    if (!userMessage) {
        return;
    }

    finalizingRecognition = true;
    clearSpeechTimers();

    finalTranscript = "";
    interimTranscript = "";

    updateLiveTranscript();

    if (recognition && recognitionActive) {
        try {
            recognition.stop();
        } catch (error) {
            console.warn("Recognition stop error:", error);
        }
    }

    sendMessage(userMessage);
}

// -------------------- SEND MESSAGE TO FASTAPI --------------------

async function sendMessage(message) {

    const userMessage = String(message || "").trim();

    if (!userMessage || isSending) return;

    const backendMessage = normalizePhoneMessage(userMessage);

    isSending = true;

    clearSpeechTimers();

    if (recognition && recognitionActive) {
        try {
            recognition.stop();
        } catch (error) {
            console.warn(error);
        }
    }

    recognitionActive = false;
    isListening = false;

    addMessage(userMessage, "user");

    updateStatus("Processing your request...", "processing");

    try {

        const response = await fetch(API_URL, {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                message: backendMessage,
                session_id: sessionId
            })
        });

        const data = await response.json();

        if (!response.ok) {

            console.error("Backend error response:", data);

            throw new Error(
                data.detail ||
                data.message ||
                `Server error: ${response.status}`
            );
        }

        // Keep the session ID returned by the backend,
        // if the backend includes one.

        if (
            typeof data.session_id === "string" &&
            data.session_id.trim()
        ) {

            sessionId = data.session_id;

            sessionStorage.setItem(
                "appointment_session_id",
                sessionId
            );
        }

        const assistantMessage = extractAssistantText(data);

        if (!assistantMessage) {

            console.error("Unexpected backend response:", data);

            throw new Error("No assistant response received.");
        }

        addMessage(assistantMessage, "assistant");

        await speakText(assistantMessage);

    } catch (error) {

        console.error("Chat request failed:", error);

        const errorMessage =
            "Sorry, I couldn't process your request. Please try again.";

        addMessage(errorMessage, "assistant");

        updateStatus(
            "Unable to connect to the assistant",
            "error"
        );

    } finally {

        isSending = false;
        finalizingRecognition = false;

        if (
            autoListenEnabled &&
            hasStartedConversation &&
            !isSpeaking
        ) {

            clearTimeout(restartTimer);

            restartTimer = setTimeout(() => {
                startListening();
            }, RESTART_DELAY);
        }
    }
}

// -------------------- TEXT TO SPEECH --------------------

let selectedTTSVoice = null;

function loadTTSVoices() {

    if (!("speechSynthesis" in window)) return;

    const voices = window.speechSynthesis.getVoices();

    if (!voices.length) return;

    const preferredNames = [
        "Microsoft Aria",
        "Microsoft Jenny",
        "Google US English",
        "Samantha",
        "Microsoft Zira"
    ];

    selectedTTSVoice = voices.find(voice =>
        preferredNames.some(name =>
            voice.name.toLowerCase().includes(name.toLowerCase())
        )
    );

    if (!selectedTTSVoice) {
        selectedTTSVoice = voices.find(voice =>
            /^en/i.test(voice.lang)
        );
    }

    if (!selectedTTSVoice) {
        selectedTTSVoice = voices[0];
    }

    console.log(
        "Selected assistant voice:",
        selectedTTSVoice.name
    );
}

function speakText(message) {

    return new Promise(resolve => {

        if (
            !("speechSynthesis" in window) ||
            !message
        ) {
            resolve();
            return;
        }

        window.speechSynthesis.cancel();

        const utterance =
            new SpeechSynthesisUtterance(message);

        if (selectedTTSVoice) {
            utterance.voice = selectedTTSVoice;
            utterance.lang = selectedTTSVoice.lang;
        } else {
            utterance.lang = "en-IN";
        }

        utterance.rate = 1;
        utterance.pitch = 1;
        utterance.volume = 1;

        utterance.onstart = function () {

            isSpeaking = true;

            updateStatus("AI is speaking...", "ai");
        };

        utterance.onend = function () {

            isSpeaking = false;

            updateStatus("Response completed", "idle");

            resolve();
        };

        utterance.onerror = function (event) {

            console.error("Text-to-speech error:", event.error);

            isSpeaking = false;

            resolve();
        };

        window.speechSynthesis.speak(utterance);
    });
}

// -------------------- MICROPHONE BUTTON --------------------

if (micButton) {

    micButton.addEventListener("click", function () {

        if (!recognition) {

            updateStatus(
                "Speech recognition is not supported",
                "error"
            );

            return;
        }

        if (isListening || recognitionActive) {
            stopListening();
            return;
        }

        hasStartedConversation = true;
        autoListenEnabled = true;

        startListening();
    });
}

// -------------------- INITIALIZATION --------------------

function initializeAppointmentAssistant() {

    console.log("Appointment Voice Assistant initialized.");

    if ("speechSynthesis" in window) {

        loadTTSVoices();

        window.speechSynthesis.onvoiceschanged =
            loadTTSVoices;
    }

    if (!recognition) {

        updateStatus(
            "Speech recognition is not supported in this browser",
            "error"
        );

        return;
    }

    autoListenEnabled = true;
    hasStartedConversation = false;

    updateStatus(
        "Ready. Click the microphone to start.",
        "idle"
    );

    if (liveTranscriptText) {
        liveTranscriptText.textContent =
            "Your speech will appear here...";
    }

    window.addEventListener("beforeunload", function () {

        if ("speechSynthesis" in window) {
            window.speechSynthesis.cancel();
        }

        if (recognition && recognitionActive) {
            try {
                recognition.stop();
            } catch (error) {
                console.warn(error);
            }
        }
    });
}

// -------------------- START APPLICATION --------------------

if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        initializeAppointmentAssistant
    );

} else {

    initializeAppointmentAssistant();
}
