# Peer: AI-based Virtual Peer Bot

A web prototype of the AI virtual peer bot described in *Functions of AI based virtual peer bot.docx*.
It gives students academic help, coaching on study behaviour, and progress monitoring in one place.

| Part | Service | Without it configured |
|---|---|---|
| AI answers | **Groq** (`openai/gpt-oss-120b`) | Rule-based offline replies |
| Database | **Supabase** (PostgreSQL) | Local SQLite file `peerbot.db` |
| Push notifications | **Firebase Cloud Messaging** | In-page reminders while the tab is open |

Each service is optional, so the app runs from the first minute and improves as you add keys.
The status line at the bottom of the sidebar shows what's active.

## Run it

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. All settings go in the [.env](.env) file next to `app.py`.
Restart the app after editing it.

## Accounts and classes

- **Teacher:** on the sign-in page choose *I'm a teacher*, name the class, and you get a six-letter
  **class code**. The *Your class* page shows the code and a join link to send to students.
- **Student:** choose *Join a class* and enter the code, your name, your email or student ID, and a password.
- Each student's chats, marks, study time and progress are private to them. The teacher sees a
  roster of risk levels, engagement, study minutes, average marks and last-seen dates, but never chats.
- **Several teachers, several classes:** a class (for example "CS Year 1, Section A") can have several
  teachers, and a teacher can teach in several classes. Each class has two codes: a six-letter
  **class code** for students, and an eight-letter **teacher code** that colleagues use to join
  (*I'm a teacher → Join a colleague's class*, or *All your classes → Join a colleague's class*).
  Teachers switch between their classes from the sidebar.
- **Subjects:** each teacher adds the subjects they teach in each class, at sign-up or on the
  *Your class* page. A subject belongs to one teacher per class ("Physics · Mr Rao"). Teachers post
  homework only for their own subjects, and can remove only their own subjects and homework, plus
  anything students shared. Every subject field in the app is a dropdown of the class's subjects,
  and the server rejects anything else. Removing a subject doesn't change records already saved under it.
- **Roster:** every teacher of a class sees all its students' signals, with each student's average
  both in that teacher's own subjects and across all subjects.
- **Homework:** what the teacher posts on the *Homework* page appears on every student's *Plan* page
  with a push notification. Each student ticks off their own copy, and everyone sees "x of y done".
- **Sharing:** students can tick *Share with my class* when adding something (for example a group
  revision session). It then appears on everyone's Plan page, credited to them.
- Passwords are stored as salted hashes. Sign-in cookies are signed with `PEERBOT_SECRET_KEY`,
  which the app generates in `.env` on first run.

**Try it with sample data:** `python app.py --demo` creates two demo classes (Section A and B) shared
by two teachers, `teacher@demo` (Ms Priya Nair: Mathematics, Programming) and `physics@demo`
(Mr Arun Rao: Physics, English), plus nine students with different study patterns (`aisha@demo`,
`rahul@demo`, `meera@demo`, `arjun@demo`, `sara@demo`, `kabir@demo` in A; `nikhil@demo`, `fatima@demo`,
`dev@demo` in B). Every password is `demo1234`. Remove it all with `python app.py --remove-demo`.

**Letting the class use it:** by default the app is only reachable on this computer. To open it to
devices on the same Wi-Fi, set `PEERBOT_HOST=0.0.0.0` in `.env` and give students
`http://<this computer's IP>:5000`. For use outside one network, host it online with HTTPS
(browsers only allow push notifications on HTTPS sites or `localhost`).

If the app ever finds tables from the old single-student version, it renames them to `v1_*` instead
of deleting them.

## Setup

### 1. Groq (AI), about 2 minutes, free tier
1. Sign in at https://console.groq.com and open **API Keys → Create API Key**.
2. Paste it into `.env`: `GROQ_API_KEY=gsk_...`
3. Optional: change `GROQ_MODEL`. Production models are listed at https://console.groq.com/docs/models.

The free tier has rate limits. If many students chat at once, some replies fall back to offline
mode until the limit resets.

### 2. Supabase (database), about 5 minutes, free tier
1. Create a project at https://supabase.com/dashboard. Choose a region near you and **save the database password**.
2. In the project, click **Connect** and copy the **Transaction pooler** connection string (port `6543`).
3. Paste it into `.env` as `SUPABASE_DB_URL=...`. You can leave `[YOUR-PASSWORD]` in the link and put
   the password on its own line, `SUPABASE_DB_PASSWORD=...` (special characters are handled for you).
4. Restart the app. It creates all tables automatically. You can view them under **Table Editor** in Supabase.

Choose a Supabase region close to where the app runs. Analysis pages load the learner's records
in a single database request and calculate locally, so a distant region costs about 0.3 s per
page instead of a long wait.

Tables are created with Row Level Security enabled and no policies, so Supabase's public REST API
(the "anon" key) cannot read student data. Only this server, which connects with the database
password, can.

### 3. Firebase (push notifications), about 10 minutes, free
1. Create a project at https://console.firebase.google.com.
2. **Project settings → General → Your apps → Add app → Web (</>)**. Copy `apiKey`, `authDomain`,
   `projectId`, `messagingSenderId` and `appId` into the matching `FIREBASE_...` lines in `.env`.
3. **Project settings → Cloud Messaging → Web Push certificates → Generate key pair**. Copy the key
   into `FIREBASE_VAPID_KEY`.
4. **Project settings → Service accounts → Generate new private key**. Save the downloaded file in
   this folder as `firebase-service-account.json`. It's a secret and is excluded by `.gitignore`.
5. Restart, open **Planner → Enable notifications**, allow notifications, then click **Send a test**.

The server sends a push 24 hours and 1 hour before each deadline, plus an evening nudge (at
`PEERBOT_DAILY_NUDGE_HOUR`, default 18:00) if no study was logged that day. Each reminder is
sent only once. Browsers only allow push on `localhost` or HTTPS sites, so a hosted deployment
needs HTTPS.

## How the 15 functions are implemented

| # | Function (from the document) | Where | How |
|---|---|---|---|
| 1 | Answering academic queries | Chat | The AI explains step by step and checks understanding with a follow-up question |
| 2 | Personalised study guidance | Chat, Planner | Each turn includes a learner snapshot (subjects, marks, goals, learning style, deadlines); generated study plans |
| 3 | Monitoring learning activities & interaction patterns | `analytics.activity_summary` | Logs visits, chats, study sessions, posts and task completions; active days, peak hour, daily minutes |
| 4 | Reminders for assignments, exams, schedules | Planner + Firebase | Due-soon/overdue badges, nudges, and push notifications 24 h and 1 h before deadlines |
| 5 | Motivational messages | Chat sidebar, evening push | Quote of the day plus a message based on this week's engagement; praise for streaks and targets |
| 6 | Healthy digital habits | Focus tab | Leisure screen-time log against a personal limit, daily habit tips, late-night wind-down nudge |
| 7 | Peer discussions & collaborative learning | Discuss tab | Topic threads; "Ask Peer to join in" adds a post that corrects misconceptions and invites quieter students |
| 8 | Self-regulated learning & time management | Planner, Focus | Goals, daily targets, study blocks, Pomodoro timer, AI study plans |
| 9 | Recommending resources | Resources tab | Khan Academy, MIT OCW, OpenStax, YouTube and Wikipedia links for weak subjects, preferred format first |
| 10 | Adaptive interventions | Progress → Suggested next steps | Each risk factor maps to one concrete action with a link to the right tab |
| 11 | Tracking progress & performance | Progress tab | Marks per subject, averages, trends, charts, engagement score |
| 12 | Identifying reduced participation & academic risk | `analytics.risk_assessment` | Weighted rules (inactivity, falling study time, overdue work, low or declining scores, distraction, screen time) give a low/moderate/high level, with the evidence shown |
| 13 | Nudging toward positive behaviour | Sidebar, push | Short, specific, positive prompts (start small, weakest subject first, protect the streak) |
| 14 | Concentration & fewer distractions | Focus tab | Timed focus sessions, a distraction counter, automatic breaks, distractions-per-25-min metric |
| 15 | 24-hour support | Whole app | Always available; falls back to offline answers if the AI service is unreachable |

## Engagement score (0–100, last 7 days)

| Component | Points | Measure |
|---|---|---|
| Active days | 30 | days with any learning activity / 7 |
| Study time | 30 | minutes studied / (daily target × 7) |
| Task completion | 20 | share of tasks completed (30 days) |
| Interaction | 10 | chats + discussion posts (10 = full marks) |
| Focus quality | 10 | fewer distractions per 25 minutes scores higher |

All risk thresholds are in `THRESHOLDS` at the top of [analytics.py](analytics.py).

## Files

| File | Purpose |
|---|---|
| `app.py` | Flask server, JSON API, `.env` loading, demo class (`--demo`) |
| `auth.py` | Sign-up, sign-in, class codes, password hashing, teacher-only checks |
| `bot.py` | Groq integration (plus optional Claude), learner context, offline responder |
| `database.py` | Supabase/PostgreSQL or SQLite storage; one set of SQL for both |
| `notifications.py` | Firebase Cloud Messaging: device tokens, reminder scheduler, service worker |
| `analytics.py` | Monitoring, progress, risk, nudges, interventions, motivation, resources |
| `templates/index.html`, `static/` | Single-page interface |

## Research and privacy notes

- With Groq on, chat messages and a learner snapshot (name, subjects, marks, deadlines) are sent
  to Groq's servers. With Supabase on, all records are stored in your Supabase project. Mention
  both in your ethics application and consent form, and consider pseudonyms in the Profile.
- Prototype limits: one learner per installation (no logins), and the risk rules are transparent
  heuristics rather than a validated model.
