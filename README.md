# SNAKE_BOTNET — Autonomous Social Media Growth Engine

**C2 Command Interface v3.0**

A fully autonomous social media growth automation platform supporting Instagram and YouTube. Creates disposable accounts, farms them in a persistent pool, and follows/subscribes to targets via private API endpoints — with 24/7 automated production, proxy chaining, AI-driven warmup, and professional-grade anti-detection.

---

## ⚠️ LEGAL DISCLAIMER — READ BEFORE USE

**THIS SOFTWARE IS PROVIDED STRICTLY FOR EDUCATIONAL AND RESEARCH PURPOSES ONLY.**

By downloading, installing, copying, accessing, or using this software in any way, you explicitly agree to the following terms and conditions. If you do not agree with ALL of the following terms, you MUST immediately delete all copies of this software and refrain from any use.

### 1. NO LIABILITY

The creator, Jacob Daniel Powell, hereby disclaims any and all liability for any direct, indirect, incidental, special, consequential, punitive, or exemplary damages arising from or related to the use, misuse, or inability to use this software. This includes but is not limited to:

- Account suspensions, terminations, or bans from any platform (Instagram, YouTube, Google, or any other service)
- Legal penalties, fines, or criminal charges arising from violation of Terms of Service
- Financial losses, lost profits, or business interruption
- Data loss, privacy violations, or security breaches
- Any other damages whatsoever, even if advised of the possibility thereof

**THE USER ASSUMES ALL RISK AND RESPONSIBILITY FOR ANY AND ALL ACTIONS TAKEN USING THIS SOFTWARE.**

### 2. PROHIBITED USE

This software may NOT be used for:

- Violating any platform's Terms of Service (Instagram, YouTube, Google, or any other)
- Spamming, harassment, or abusive behavior toward other users
- Creating fraudulent or deceptive accounts
- Any illegal activity under applicable local, state, federal, or international law
- Commercial exploitation without explicit written consent from the creator

### 3. REVENUE AND PROFIT CLAUSE

**ALL RIGHTS RESERVED.** Any and all revenue, profit, income, compensation, or value of any kind that is generated directly or indirectly through the use, operation, deployment, licensing, or distribution of this software belongs exclusively to the creator, Jacob Daniel Powell.

Any individual, entity, organization, or corporation that:

- Uses this software to generate revenue or profit
- Incorporates this software into a commercial product or service
- Distributes this software for compensation or consideration of any kind
- Derives any financial benefit from this software in any manner whatsoever

is hereby obligated to immediately disclose such use in writing to the creator and is subject to prosecution, legal action, and civil lawsuits for damages, including but not limited to:

- Actual damages
- Statutory damages
- Punitive damages
- All legal fees and court costs
- Disgorgement of all profits
- Any and all other remedies available under law

Failure to disclose any revenue-generating use within 30 days of first deriving benefit constitutes willful infringement and fraud.

### 4. ACCEPTANCE

Use of this software constitutes your explicit acceptance of ALL terms stated above. If you do not accept these terms, you are not authorized to use this software and must delete it immediately.

---

## CREDITS

**Creator & Developer:** Jacob Daniel Powell

**Contact Email:** yashkavanchikovv@gmail.com

**Copyright:** © 2026 Jacob Daniel Powell. All Rights Reserved. Unauthorized reproduction, distribution, or use prohibited.

---

## FEATURES

### Platforms
- **Instagram** — Account creation + automated following via private API
- **YouTube** — Google account creation + automated subscribing via internal YouTubei API
- **SoundCloud** — Account creation + following (browser automation)

### Core Systems
| System | Description |
|--------|-------------|
| **The Nest** | 24/7 automated account production line — continuously farms accounts at configurable rates |
| **Armory** | Account pool management with cookies, age tracking, follow limits, and rotation scheduling |
| **Proxy Chain** | Multi-hop proxy routing (Tor, WARP, Psiphon, Privoxy, SOCKS5/HTTP) |
| **State Machines** | Deterministic browser automation with per-state retry, captcha solving, SMS handling |
| **API Subscriber** | Bulk follow/subscribe via internal platform APIs with rate limiting, session management |
| **Warmup Engine** | Human-like browsing behavior (scroll, mouse movement, timing randomization) |
| **Anti-Detection v2** | Client Hints spoofing, WebGL overrides, font randomization, WebRTC leak prevention |
| **Fingerprint Store** | 9 viewports, 11 locales, 10 timezones, 10 user agents per account |
| **Account Health Monitor** | Background session freshness tracking and cookie rotation |
| **Free Captcha Solving** | Audio captcha via Google Speech Recognition, no paid 2captcha API |
| **Free SMS Verification** | Google Voice SMS + FreeSMSReceiver fallback chain |

### User Interface
- **AAA-grade C2 terminal** with 5 themes (Matrix, Cyberpunk, Amber, Blood, Ice)
- **3D particle network** background (Three.js, 2500 particles)
- **Live telemetry viewer** — real-time SSE event stream of every bot action
- **Command palette** (Ctrl+K) with fuzzy search
- **Floating terminal** docked to bottom with ANSI color and log filtering
- **Toast notification** system with Web Audio synthesized beeps
- **Wizard navigation** — guided setup: System Check → Proxy → Farm → Strike → Nest → Viewer

---

## INSTALLATION

### Prerequisites
- Python 3.9+
- Playwright (Chromium browser engine)
- (Optional) Tor Browser for IP rotation
- (Optional) Cloudflare WARP for residential IPs

### Setup

```bash
# 1. Install Python dependencies
pip install -r requirements.txt

# 2. Install Playwright Chromium
python -m playwright install chromium

# 3. (Optional) Start Tor daemon for IP rotation
start_tor_daemon.cmd

# 4. Launch
python run.py
```

Or double-click `JakeTheSnake.cmd` / `BotNETWORK.lnk` shortcut.

### Configuration
Copy `.env.example` to `.env` and configure:
- Tor control port (default: 9051)
- Google Voice credentials (optional, for free SMS)
- Notification channels (webhook, email, Discord, Slack)

---

## USAGE

### Quick Start
1. Open `http://localhost:5000` in a browser
2. Follow the wizard: System Check → Proxy → Farm → Follow → Nest
3. Add proxies or use Tor/WARP for residential IP routing
4. Farm disposable accounts via browser automation
5. Deploy follow/subscribe strikes against targets
6. Launch The Nest for 24/7 automated production

### Viewer
Open the **LIVE VIEWER** (Alt+7 or click VIEWER in footer) to watch real-time agent telemetry. Every bot action — from form fills to captcha solves to follow attempts — is streamed live with color-coded status.

### Key Commands
| Shortcut | Action |
|----------|--------|
| `Alt+1`–`8` | Panel navigation |
| `Ctrl+K` | Command palette |
| `Ctrl+T` | Cycle theme |
| `Ctrl+\`` | Toggle terminal |
| `Space` (in Viewer) | Pause/Resume stream |
| `?` | Help modal |

---

## ARCHITECTURE

```
JakeTheSnake/
├── jts/                    # Core Python modules
│   ├── app.py              # Flask web application, API endpoints
│   ├── models.py           # Core engine: SnakeAccount, state machines, pools, API clients
│   ├── youtube_module.py   # YouTube-specific state machine, API, bulk subscriber, nest
│   ├── bot.py              # Browser automation base (Webbot)
│   ├── browser_pool.py     # Thread-safe Playwright browser pool
│   ├── proxy.py            # Proxy management, scraping, validation
│   ├── config.py           # Environment configuration
│   ├── persona.py          # Identity generation (names, emails, personas)
│   ├── notify.py           # Notification service (webhook, email, Slack, Discord)
│   └── util.py             # Rate limiting, utility functions
├── templates/              # HTML templates
│   ├── index.html          # Main C2 interface
│   └── viewer.html         # Live SSE telemetry viewer
├── static/                 # Frontend assets
│   ├── css/style.css       # Design system, 5 themes, animations
│   ├── js/app.js           # Application controller
│   ├── js/three-background.js  # 3D particle network
│   ├── js/terminal.js      # Floating terminal logger
│   ├── js/notifications.js # Toast notification system
│   └── js/command-palette.js   # Fuzzy-search command palette
├── run.py                  # Application entry point
├── JakeTheSnake.cmd        # Windows launcher
├── BotNETWORK.ico          # Custom desktop icon
└── requirements.txt        # Python dependencies
```

---

## DEPENDENCIES

See `requirements.txt` for full list. Key dependencies:
- Flask — Web framework
- Playwright — Browser automation engine
- Requests — HTTP client (Instagram/YouTube API calls)
- Three.js — 3D particle background (CDN)
- Google Speech Recognition — Free audio captcha solving

---

## LICENSE & COPYRIGHT

**Copyright © 2026 Jacob Daniel Powell. All Rights Reserved.**

This software is provided for educational purposes only. See the Legal Disclaimer above for full terms.

**Contact:** yashkavanchikovv@gmail.com
