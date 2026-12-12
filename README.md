# AI-Powered Appointment Booking Chatbot

An AI-powered appointment booking chatbot that allows users to book, check, and cancel appointments through a conversational interface. It uses Dialogflow CX for natural language understanding and a FastAPI backend for processing appointment requests.

## Features

- **Conversational Chatbot:** Interacts with users using natural language.
- **Appointment Booking:** Collects customer name and mobile number.
- **Date Validation:** Rejects past dates and accepts valid future dates.
- **Time Slot Selection:** Allows users to select their preferred appointment time.
- **Appointment Confirmation:** Provides confirmation after successful booking.
- **Check Appointment:** Allows users to check existing appointments.
- **Cancel Appointment:** Supports appointment cancellation.
- **Voice Interaction:** Supports speech-to-text and text-to-speech interaction.
- **Admin Dashboard:** Provides an interface for managing appointments.

## Technologies Used

| Category | Technologies |
|---|---|
| Conversational AI | Dialogflow CX |
| Backend | Python, FastAPI |
| Database | Supabase |
| Frontend | HTML, CSS, JavaScript |
| Voice | Speech-to-Text, Text-to-Speech |
| API | REST API |

## Project Structure

```text
appointment-management/
│
├── frontend/
│   ├── admin.css
│   ├── admin.html
│   ├── admin.js
│   ├── index.html
│   ├── script.js
│   └── style.css
│
├── main.py
├── requirements.txt
├── .gitignore
└── README.md
```

## Installation and Setup

### 1. Clone the Repository

```bash
git clone https://github.com/priyanaka-29/AI-Appointment-Booking-Chatbot.git
```

### 2. Open the Project Folder

```bash
cd AI-Appointment-Booking-Chatbot
```

### 3. Create a Virtual Environment

```bash
python -m venv venv
```

### 4. Activate the Virtual Environment

Windows:

```bash
venv\Scripts\activate
```

### 5. Install Dependencies

```bash
pip install -r requirements.txt
```

### 6. Configure Environment Variables

Configure the required environment variables for Dialogflow CX and Supabase.

Do not upload API keys, passwords, service account credentials, or `.env` files to GitHub.

### 7. Run the FastAPI Application

```bash
python -m uvicorn main:app --reload --host 0.0.0.0 --port 8010
```

The backend will be available at:

```text
http://localhost:8010
```

## Application Workflow

1. User interacts with the chatbot.
2. Dialogflow CX understands the user's request.
3. The chatbot collects appointment details.
4. The backend validates the date and processes the request.
5. Appointment information is managed through Supabase.
6. The chatbot provides the appropriate response.

## Future Enhancements

- Multilingual conversation support
