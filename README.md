# UIUC Course Availability Monitor

A lightweight Python/Selenium utility that monitors manually opened UIUC registration search results for target CRNs and sends optional availability alerts.

This project started as a personal automation script and has been cleaned for portfolio review. It does not register for courses, bypass authentication, or store UIUC credentials. The user signs in through the official UIUC Self-Service portal and keeps control of any registration action.

## Features

- Monitors selected CRNs from the registration search results page.
- Uses configurable, randomized refresh intervals.
- Supports optional PushPlus and Twilio phone alerts through environment variables.
- Provides a console pause menu for adding or removing CRNs while the monitor is running.
- Keeps secrets out of source control through `.env`-style configuration.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` with target CRNs and optional alert settings.

## Usage

```bash
python sniper.py
```

The script opens UIUC Self-Service in Chrome. Sign in manually, navigate to Register for Classes, run a search for the courses you want to monitor, then return to the console and press Enter.

Press `p` in the console to pause monitoring and edit the CRN list.

## Responsible Use

This repository is intended for personal productivity and portfolio review. Use a respectful refresh interval, follow university system policies, and verify all availability information directly in UIUC Self-Service before taking any action.

## Portfolio Note

The main engineering value of this project is not the domain itself, but the practical automation design: browser orchestration, failure recovery, alert integration, interactive runtime controls, and secure configuration handling.

## Copyright

Copyright (c) 2026 Hongdi Zheng. All rights reserved.

This repository is shared publicly for portfolio and recruiting review only.
