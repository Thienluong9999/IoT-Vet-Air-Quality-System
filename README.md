IoT Vet Air Quality System

An IoT-based real-time air quality monitoring and prediction system for veterinary/livestock environments, built with ESP32, React + Node.js (SQLite), and Machine Learning.

**OVERVIEW**

    The air quality in veterinary clinics is often severely affected by waste odors and chemicals used in medical treatments, which can easily increase the risk of respiratory infections in both animals and staff. However, most facilities still assess pollution levels based on human perception—a method that is highly susceptible to inaccuracies when people become accustomed to certain odors—or rely solely on ventilation systems operating on fixed schedules. This study designs an IoT monitoring station using an ESP32 microcontroller combined with gas, temperature, and humidity sensors to automatically monitor environmental conditions while providing early warnings of odor outbreaks. Instead of manually setting warning thresholds, which are easily affected by sensor drift, the research team processes noise directly on the device, uses the K-Means algorithm to objectively divide pollution into four levels, and integrates an online Multivariate Linear Regression (MOLR) model to predict trends three minutes in advance. Experimental results show that the system closely identifies peak activity periods (such as feeding and cleaning times), reduces prediction errors in peak regions to 3.88%, and eliminates more than half of false alarms through the noise filtering mechanism. This solution demonstrates that machine learning algorithms can operate smoothly on compact hardware, helping clinics proactively control air quality rather than only taking action after unpleasant odors have accumulated.


**System Architecture**
Preview unavailable
    Interactive architecture diagram: </>docs/Project_structure.html

**Project Structure**

IoT_Vet_Air_Quality_System/
├── Dashboard/               # Web Dashboard (React, Tailwind CSS) & Backend (Express, SQLite)
│   ├── Backend/             # REST API, SSE real-time stream & Google Sheets sync
│   ├── database/            # SQLite database (database.sqlite)
│   └── src/                 # Frontend React source code
├── Firmware_esp32/          # ESP32 Arduino firmware & hardware schematics
│   ├── firmware/            # Full_version & legacy ThingSpeak version
│   └── hardware/            # Hardware & system architecture diagrams
├── MLTrain_Notebook/        # Machine Learning datasets & training notebooks
│   ├── datasets/            # Train, validation, and test datasets
│   └── Notebook/            # ML model training notebooks & docs
└── docs/                    # Project reports, presentation slides & architecture HTML

**Tech Stack**

Hardware/Firmware: ESP32, [Sensor names, e.g. DHT22, MQ-2, MQ-3, MQ-4]
Frontend: React, Vite, Tailwind CSS, Recharts, Lucide Icons
Backend & Database: Node.js, Express, Server-Sent Events
Machine Learning: Python, [Libraries/Models used, e.g. Scikit-learn, XGBoost, etc.]

**Quick Start**

# 1.Run the Dashboard(Backend+Frontend)
cd Dashboard
npm install
npm run dev
Open your browser at: http://localhost:5173

# 2.Flash ESP32 Firmware
Open the sketch in Firmware_esp32/firmware/Full_version/ using Arduino IDE.
Configure your Wi-Fi credentials and server endpoint (POST /api/sensor-data).
Upload to your ESP32 board.

**Hardware Setup**
Preview unavailable

**Authors**

## Luong Ngoc Thien - Project Leader
[![GitHub](https://github.com/Thienluong9999)]
System Design| Embeded Development| Machine Learning | AI-Assisted Development

Responsibilities:
    System Design: Designed the overall system architecture and defined system components.

    Embedded Firmware: Developed ESP32 firmware for sensor data acquisition and hardware communication.

    Data Analysis: Processed, preprocessed, and analyzed collected sensor data.

    Machine Learning: Developed, trained, and evaluated machine learning models.

    AI-Assisted Development: Leveraged AI tools for code generation, debugging, code optimization, and development workflow acceleration.

## Tran Bao Van - Dashboard Developer
[![GitHub](https://github.com/KelismaV)]
Dashboard Developer | AI-Assisted Development

Responsibilities:
    Dashboard Development: Designed and developed the project dashboard, including user interface design, data visualization, and system monitoring.

    AI Assistant Integration: Integrated AI assistant capabilities into the system to support intelligent user interaction and assistance.

## Nguyen Viet Hieu - Dashboard Developer
[![GitHub](https://github.com/NOOB2K6)]
Dashboard Developer | AI-Assisted Development

Responsibilities:
    Dashboard Development: Designed and developed the project dashboard, including user interface design, data visualization, and system monitoring.

    AI Assistant Integration: Integrated AI assistant capabilities into the system to support intelligent user interaction and assistance.

## Vu Thuy Linh - Dashboard Developer
[![GitHub](https://github.com/NOOB2K6)]
Dashboard Developer | AI-Assisted Development

Responsibilities:
    Dashboard Development: Designed and developed the project dashboard, including user interface design, data visualization, and system monitoring.

    AI Assistant Integration: Integrated AI assistant capabilities into the system to support intelligent user interaction and assistance.

**Acknowledgements**

# Doan Thi Thu Ha - Project Communications
Project Communications | Competition Outreach

Contributions:
Project Communications: Managed project communications and promotional activities.

Competition Outreach: Represented and promoted the project in competitions and related events.

# Project Support

We would like to acknowledge the following individuals for their participation and support throughout the project:

Nguyen Van Danh

Kieu Hong Dinh

Phan Van Hai

Nguyen Thanh Cong

Their participation as interns provided additional support during the project development process.

**License**
This project is licensed under the MIT License - see the LICENSE file for details.