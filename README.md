# Smart Library Management Tracking System

A NoSQL MongoDB-based library management web application built with Python to streamline book tracking and student requests.

## Key Features
- QR code-based book issue and return workflow
- Bulk CSV catalog import
- Stock availability filtering
- Student waiting-list restock notifications

## Tech Stack
- Python (`main.py`, `database.py`, `pyproject.toml`, `src/`, `templates/`)
- MongoDB (local / Atlas connection via `MONGO_URI`)

## Local Setup
1. Install dependencies from `pyproject.toml`.
2. Ensure MongoDB is running locally (`mongodb://localhost:27017/`) or configure `MONGO_URI`.
3. Run `main.py` to start the application.
