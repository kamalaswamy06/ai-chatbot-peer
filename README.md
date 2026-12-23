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

## Signing in: one page for students, one for teachers

- **http://127.0.0.1:5000/login** is the welcome page: *Continue as* **Student** or **Teacher**.
- **/login/student**: *Sign in*, or *Join a class* with the code from the teacher. A join link
  (`/login/student?code=K7M2QX`, from *Class → Invite Students*) opens *Join a class* with the code filled
  in. Older links (`/login?code=...`) still work.
- **/login/teacher**: *Sign in*, or *Create account*.
- Each page signs in only its own kind of account. A student on the teacher page (or the other way
  round) is told so, with a link to the right page that keeps the ID they typed. A wrong password never
  reveals which kind of account an ID is.
- Signing out, or a session running out, goes back to that person's own sign-in page.
- Already signed in? Your own kind of sign-in page goes straight into Peer. The other kind (say, a
  teacher opening the student page to try a student account) shows the page with *Continue as …* at
  the top. Signing in there switches accounts on that device.

## On a phone: laid out like an iPhone app

Below 761 pixels wide (any phone), Peer looks and behaves like an iOS app:

- **Tab bar** at the bottom. Students: *Talk, Plan, Focus, Progress* and *More* (a sheet with Study group,
  Reading list, About you and Sign out). Teachers: *Class, Material, Tasks, Group, You*. Tapping the tab
  you're on scrolls back to the top.
- **Navigation bar** on top: clear over each page's large title, turning to frosted glass with the title
  small in the middle once you scroll. Your initials on the right open *About you*; teachers switch class
  from the menu on the left.
- **The More sheet** slides up on a spring. Close it with *Done*, by tapping outside, with Escape, or by
  dragging it down (it follows your finger, and can be caught mid-animation).
- **Peer's notes** come down from the top like a notification banner; swipe one up to put it away.
- **Talk** fills the screen like Messages: the box starts one line tall, grows as you type, and the
  keyboard's return key says *Send*.
- Colours as in iPhone apps: black, white and grey, with blue for everything you press (filled
  buttons, grey buttons with blue labels, links, switches, the selected tab, your chat bubbles).
- Inset grouped cards, 44-point touch targets, 16 px text in fields (so iOS doesn't zoom), and room left
  for the notch and the home indicator.
- **iPad and small laptops** (761–1024 px): a slimmer sidebar and one column of content.
- It follows the phone's settings: Dark Mode, Reduce Motion (slides become fades), Reduce Transparency
  (no glass) and Increase Contrast.

**Add to Home Screen:** open Peer in Safari on an iPhone, tap *Share → Add to Home Screen*. It then opens
full screen with its own icon, like an app (Android Chrome: *Install app*, which also needs HTTPS). The
phone has to reach Peer at a real address: `127.0.0.1` only works on the computer running it, so put Peer
online first.

## Accounts and classes

**Teacher menu:** Class, Upload Study Material, Tasks / Homework, Study group, About you. *Class* has three sub-tabs:
Create Class, Your Classes (your classes and the students in the one you're viewing), and Invite
Students. *Tasks / Homework* has four: **Subjects handled** (opens first) lists every paper the teacher
teaches, class by class, with how many tasks they've posted in each and which papers colleagues teach
there; papers still free can be added with one click and their own removed, and **Create task** next to a
paper opens *Create Task* with that paper chosen. Then **Create Task**, whose *Paper* list has only the
papers the teacher handles, in all their classes, grouped by class (every task needs one; the task goes to
that paper's class, and Peer then shows that class), **Track Submissions**, **Review and Assign Marks**,
and **Consolidated Mark Sheet**. Links can open a sub-tab directly, e.g. `/#tasks/consolidated`.

- **Teacher:** on the welcome page choose *Teacher*, then *Create account* (name, email,
  password). Peer then opens *Class → Create Class*: pick the **Class** (BBA, BCA, BCA (AI & ML),
  B.Com (Regular), B.Com (BDA) or B.Com (A&F)) and the **Semester** (I to VI), then add the
  **Subjects** you teach there, and you get a six-letter **class code**. *Class → Invite Students* shows the code and a join link to send to students.
- **Student:** on the welcome page choose *Student*, then *Join a class* and enter the code, your name, your email or student ID, and a password.
- **Adding a whole class from Excel:** *Class → Invite Students → Add students from an Excel sheet*.
  Upload an `.xlsx` (or `.csv`) with one student per row: name and email or student ID / USN, plus an
  optional password column (*Download template* shows the layout; a sheet without a header row is read
  as name, ID, password). Peer first shows a preview: who will be added, who is already in the class,
  and rows with problems (missing name, an ID used twice, an ID that belongs to another account), with
  their row numbers in the sheet. Rows with problems are skipped. After confirming, the teacher sees the
  temporary passwords once and can download them as a CSV to hand out. Every imported student must
  choose their own password the first time they sign in. Old `.xls` files need saving as `.xlsx` first.
- **Sign-in slips:** *Class → Invite Students → Download sign-in slips* gives a new temporary password
  to every student added from a sheet who hasn't signed in and chosen their own password yet, as a CSV
  to print or share line by line. Earlier temporary passwords for those students stop working; students
  who have signed in are never touched.
- Each student's chats, marks, study time and progress are private to them. The teacher sees a
  roster of risk levels, engagement, study minutes, average marks and last-seen dates, but never chats.
- **Several classes:** a teacher can create each class once (*Class → Create Class*: pick the class
  and the semester, then add your subjects) and switch between them from the sidebar. A class can also have several teachers, each with their own papers
  (as in the demo). Teachers can no longer join a colleague's class with a code.
- **Deleting a class:** *Class → Your Classes → Delete*, next to each class the teacher created (a
  colleague who only teaches in it doesn't get the button). Peer first says what goes: the class's
  subjects, homework, mark sheets, discussions and study material, and its join code; and, if other
  teachers teach in it, that it goes for them too. A class with students asks what happens to their
  accounts, and for the word *delete* to be typed:
  - **Keep them** (the default): they can still sign in and use Peer, and keep their chats and study
    history. They aren't in a class any more, so Peer shows them a *Join your class* card where they
    type the code of their new class. A sheet that lists one of them says to ask them to join with
    the code, instead of adding them.
  - **Delete them too**: their accounts, chats, study history and marks are deleted, and they can't
    sign in any more.

  This can't be undone. Anyone who had the class open moves to another class they teach.
- **Subjects:** each teacher adds the subjects they teach in each class, in Create Class or
  on *Tasks / Homework → Subjects handled*. A paper belongs to one teacher per class ("Computer Architecture · Mr Rao"). Teachers post
  homework only for their own subjects, and can remove only their own subjects and homework, plus
  anything students shared. Every subject field in the app is a dropdown of the class's subjects,
  and the server rejects anything else. Removing a subject doesn't change records already saved under it.
- **Assignments:** posted under *Tasks / Homework → Create Task*. Students submit it from *Plan*
  straight away, with a written answer and/or a file (PDF, Word, PowerPoint, Excel, images, text or
  code files, ZIP; up to 10 MB). They can submit it again until it's marked, and late submissions are
  labelled as late.
- **Review and Assign Marks** lists the *tasks created* by the teacher (assignments, projects and
  tests; class events have no marks), each with its **marks allotment** right in the list: a task
  without a sheet shows **Marks out of** (starting at 10 for an assignment, 20 for a project, 25 for a
  test) and **Create sheet**; a task with one shows its Marks out of (which can still be changed, though
  not below a mark already given) and **Review and assign marks**, which opens the sheet on the right:
  each student's submission, marks and remarks. A test gets an internal assessment sheet (an older test
  posted without a paper has its paper picked next to Marks out of). Until a sheet exists, students see the
  task without "out of" marks. *Track Submissions* has the same button for each task.
- **Consolidated Mark Sheet** (its own sub-tab under *Tasks / Homework*): one row per student and one
  column per mark sheet of the teacher's tasks in the class, with each student's total, the total marks
  available and the percentage, for one paper at a time. Its paper list has only the papers the teacher
  handles in that class (the server refuses a colleague's paper).
  A blank (not marked yet, or absent) counts as 0 in the total.
- **Excel downloads:** *Download Excel* on the consolidated sheet gives a workbook with the class,
  each student's register number or email, every column's marks out of, marks, total, out of and %.
  Each task's sheet has its own *Download Excel* (submissions, marks and remarks).
- **Project work:** posted under *Tasks / Homework → Create Task* as *Project work*. It works
  exactly like an assignment: students submit a report or note plus files (for example a ZIP of
  source code), and the teacher downloads, marks and adds remarks under *Review and Assign Marks*.
- **Marks:** a blank box means absent or not yet marked. Teachers make sheets only for tasks they
  posted, and only edit their own; colleagues can view them. Students see only their own marks and
  can't change them. **All marks come from teachers**: students no longer enter marks themselves, so
  progress and risk are based on official marks. (Internal assessment and seminar sheets not tied to a
  task are no longer offered; post the test as a task instead.)
- **Roster:** every teacher of a class sees all its students' signals, with each student's average
  both in that teacher's own subjects and across all subjects.
- **Homework:** what the teacher posts under *Tasks / Homework → Create* appears on every student's *Plan* page
  with a push notification. Each student ticks off their own copy, and everyone sees "x of y done".
- **Sharing:** students can tick *Share with my class* when adding something (for example a group
  revision session). It then appears on everyone's Plan page, credited to them.
- Passwords are stored as salted hashes. Sign-in cookies are signed with `PEERBOT_SECRET_KEY`,
  which the app generates in `.env` on first run.

**Classes and subjects:** *Class → Create Class* has three parts, one below the other:

1. **Class:** BBA, BCA, BCA (AI & ML), B.Com (Regular), B.Com (BDA) or B.Com (A&F).
2. **Semester:** I to VI Semester, for every class. The class is named after both, e.g. *III Semester B.Com (A&F)*.
3. **Subjects:** the teacher creating the class types each subject they teach and presses **Add**
   (or Enter). Each one added appears in the Subjects dropdown; picking one there and pressing
   **Delete** removes it. At least one subject is needed to create the class.

Subjects are typed freely, for every class. For BCA and BCA (AI & ML), the theory papers of the
Bengaluru City University SEP syllabus are suggested as you type (BCA from the university's
"Syllabus for BCA [General], 2026-27 onwards"; BCA (AI & ML) I-IV as set by the department). A
subject that matches a paper takes the syllabus spelling and course code. The suggestions are in
[syllabus.py](syllabus.py):

| Class | Papers |
|---|---|
| I Semester BCA | Discrete Structure (24BCA11), Problem Solving Technique (24BCA12), Computer Architecture (24BCA13) |
| II Semester BCA | Data Structures (24BCA21), Object Oriented Programming Using Java (24BCA22), Operating System (24BCA23) |
| III Semester BCA | Database Management System (24BCA31), Python Programming (24BCA32), Computer Networks (24BCA33), Cyber Security (24BCA34) |
| IV Semester BCA | Artificial Intelligence (24BCA41), Design and Analysis of Algorithms (24BCA42), Internet Technologies (24BCA43), Ethical Hacking (24BCA44), Probability and Statistics (24BCASE1) |
| V Semester BCA | Web Programming (24BCA51), Data Analytics (24BCA52), Software Engineering (24BCA53), Cryptography and Network Security (24BCA54), Quantitative Techniques (24BCASE2) |
| VI Semester BCA | Machine Learning (24BCA61), Cloud Computing (24BCA62), Data Mining (24BCA63), Theory of Computation (24BCA64) |
| I Semester BCA (AI & ML) | same papers as I Semester BCA |
| II Semester BCA (AI & ML) | same papers as II Semester BCA |
| III Semester BCA (AI & ML) | Database Management System, Python Programming, Design and Analysis of Algorithms, Feature Engineering |
| IV Semester BCA (AI & ML) | Artificial Intelligence, Data Analytics, Internet of Things, Data Visualization, Probability and Statistics |

The BCA (AI & ML) papers have no course codes yet; add them in `_AIML` in `syllabus.py`.
After the class is created, each teacher adds or removes their subjects under *Tasks / Homework →
Subjects handled* (type a subject and press Add; × removes it). For BCA classes, the syllabus papers
nobody has added yet are also offered there as one-click buttons. Classes made before a change keep
their names and subjects. The Class and Semester dropdowns are built from `COURSES` and `SEMESTERS`
in `syllabus.py`, so a course added there appears in Create Class.

**Try it with sample data:** `python app.py --demo` creates *I Semester BCA, Section A (demo)* and *Section B (demo)*,
shared by two teachers: `teacher@demo` (Ms Priya Nair: Discrete Structure, Problem Solving Technique)
and `arun@demo` (Mr Arun Rao: Computer Architecture). It also adds nine students with different
study patterns (`aisha@demo`, `rahul@demo`, `meera@demo`, `arjun@demo`, `sara@demo`, `kabir@demo` in A;
`nikhil@demo`, `fatima@demo`, `dev@demo` in B), with two weeks of study and screen time and one
discussion. It has **no homework, projects, mark sheets or marks**: create those yourself as a teacher.
Every password is `demo1234`. Remove it all with `python app.py --remove-demo`.

**Letting the class use it:** by default the app is only reachable on this computer. To open it to
devices on the same Wi-Fi, set `PEERBOT_HOST=0.0.0.0` in `.env` and give students
`http://<this computer's IP>:5000`. For use outside one network, host it online with HTTPS
(browsers only allow push notifications on HTTPS sites or `localhost`).

If the app ever finds tables from the old single-student version, it renames them to `v1_*` instead
of deleting them.

## Screen time: time away from Peer (nothing to install)

While Peer is open in the browser, the page itself notices whenever a student switches to another
tab, website or app, and for how long. Browsers don't let a website see *which* other site someone is
on, so Peer speaks of "other sites or apps"; it needs no extension or permission beyond notifications.

- **The moment they leave, a heads-up:** "You have a task to do. 'Python lab record' (Python
  Programming) is due tomorrow. Don't get distracted; come back and finish it." During a focus session:
  "Stay with your focus session. You have a task to do, so don't get distracted. 14 minutes left on your
  focus timer." Peer prepares the message ahead of time (refreshed every 5 minutes and on return), so it
  appears straight away; it waits about a second first, so moving into another Peer tab doesn't count.
- **While away, encouraging reminders that say how long:** "You've been on other sites or apps for
  10 minutes. 'Python lab record' (Python Programming) is due tomorrow. Come back to Peer when you're
  ready." Each one ends with a line of motivation ("Every time you come back, your focus gets a little
  stronger."). Outside a focus session they come at 2, 5, 10, 15, 20, 30 and 45 minutes, then every
  15-30 minutes (up to 3 hours). During a focus session the first comes after 20 seconds ("...in the
  middle of your focus session. Come back and finish the last 14 minutes; you've got this."), then at
  1, 2, 3, 5, 7, 10, 15, 20, 25 and 30 minutes, and each time away counts as a distraction. The browser
  tab's title also says "14:32 left · come back to Peer" (or "Come back when you're ready"), which works
  even without notifications. Peer writes them from the student's
  pending work (overdue or upcoming assignments, tests, study minutes still to do); late at night it
  suggests sleep. A new reminder replaces the last one instead of piling up; clicking it opens Peer.
- **Coming back:** a note from Peer (top right) with a line of motivation and the one thing to do next:
  "Back to your focus session. *Focus isn't never drifting. It's coming back, like you're doing now.* You
  were on other sites or apps for 4 minutes. 9 minutes left on your timer. You can finish this." Outside
  a focus session it points to the most pressing work ("'ER diagram' was due yesterday. Twenty minutes on
  it now gets it moving."). From the third time away in a day it suggests a session with the phone in
  another room. After 30 minutes or more it's the full welcome-back note instead.
- **"Got distracted? Tap here":** each tap gets a note that changes as the taps add up ("Noted. Back to
  it" → "Twice now, and that's okay: try putting your phone face down..." → "Still here, still going"
  → "Keep coming back: ...try a 15-minute session"), with a line of motivation and the minutes left.
- Peer's notes and the Chat sidebar's reminders use a slightly larger font, so they're easy to read at a glance.
- **What isn't counted as time away:** glances under 15 seconds (they still get the heads-up), more than 3 hours (a closed laptop), choosing a
  file to submit, and moving between two Peer tabs.
- **Focus → Screen time** shows today's time away (how many times, the longest, how many during focus
  sessions, and each time with its length), the last 7 days against a healthy limit (180 minutes a day), and
  today's reminders. Students aren't asked to log phone time by hand. A day's figure is the larger of
  time away and (if used) the extension's count, since they overlap.
- **Reminders need notifications allowed** (the Focus page has a *Turn them on* link). Without them
  the student still gets the welcome-back message and the history.
- **On a phone** (Android, or an iPhone with Peer on the Home Screen): a phone pauses Peer's page the
  moment another app (Instagram, YouTube, WhatsApp...) is in front, so the page can't remind the student
  itself. Instead, as they leave, the page tells the server (`/api/away/start`, with this phone's push
  address), and the **server** sends the heads-up and the same reminders to that phone by push, until
  they come back (`/api/away/end`). This needs push set up (Firebase, below). The time away is also
  kept on the phone, so it still counts if the phone closes Peer meanwhile and they open it again.
  The Focus page then says "Reminders on, even when you switch to other apps". A phone that is locked
  looks the same to a web page as one in another app, so locking it counts as time away too.
- **Privacy:** only the student sees this. Teachers see screen time only through the existing risk
  signal ("High leisure screen time": days over the limit).
- The focus timer now follows the real clock, so it stays right while the student is on another tab
  (browsers slow down timers in background tabs).

## Encouragement: a note on every visit, praise and kind words on submissions

Students get a short note from Peer (a card at the top right; it closes by itself, stays while the
mouse is over it, and has a close button). Peer writes it from templates and the student's own
situation, so it's instant and works offline (`encourage.py`).

- **Each time they open Peer** (not on a quick reload within 3 minutes), and **when they come back after
  30 minutes or more away**: a greeting by name for the time of day ("Good morning, Asha", "Welcome back,
  Asha"), one motivational line (a different one each visit, never the one already pinned on the Chat
  page), and a word on what matters today: a kind word about work submitted during the last day and a
  half, then whatever's overdue ("It isn't too late: submit what you have..."), due soon, the study
  streak, or "nothing due right now". Late at night it suggests rest. Teachers don't get it.
- **Submitted on time: praise.** "Submitted with 2 days to spare. That's exactly how exam weeks stay
  calm. You're the first in your class to submit it." It mentions on-time runs ("That's 3 on time in a
  row"). Submitting again before the deadline: "Updated. Your new version is in before the deadline."
- **Submitted late: kind words, never a telling-off.** "Submitted, and that's what counts. You came back
  to it and finished it, a day after the deadline. That takes real effort, and your teacher can see it
  now." A few minutes late: "Just 20 minutes past the deadline, and your work is in. A few minutes doesn't
  take away the effort you put into it." Then either the next overdue piece ("One down. 'ER diagram' is
  next; twenty minutes on it today would get it moving.") or a gentle tip for next time.
- **Ticking off a task:** "Done with 2 days to spare. One less thing to carry around." or, when it's late,
  "Finished late is still finished, and it's one less thing on your mind."
- **On your plate** (Chat sidebar) also mentions the day's submissions: "Normalisation sheet went in on
  time. Well done." / "ER diagram is submitted. Finishing it is what counts."

## Study material from teachers: uploaded once, used by students and by Peer

- **Upload Study Material** (teacher menu, right after *Class*): pick the **Class** (any of the
  teacher's classes, not just the one being viewed) and the **Subject** (the teacher's own subjects
  there), then **Chapter-wise** (chapter number, and a name if wanted) or **Complete study material**,
  then the file: a **PDF or PowerPoint** (.pdf, .pptx, .ppt) up to 20 MB, with an optional note for
  students. After an upload the form stays on the same class, subject and kind, with the next chapter
  number filled in, so a teacher can upload chapter after chapter. Below the form, *Uploaded for
  <class>* lists the class's material by subject (complete material first, then chapter by chapter)
  with Download, and Delete for the teacher's own files. Each file says whether Peer can read it.
- **Students** get a push notification, and see the newest files in a **Study material** card on their
  dashboard (*Talk it through*), marked *new* for three days, with **Download** and **Ask Peer**. The
  *Reading list* page has everything under *From your teachers*, by subject. A teacher task's
  *Study material* panel on the Plan page lists the teacher's files for that paper first.
- **Peer uses the material:** the text is read out of each PDF (page by page) and .pptx (slide by
  slide, with speaker notes) once, on upload, and kept with the file (`materials.py`). With every chat
  message, Peer is told which files the class has and gets the passages that best match the question
  (up to about 4,500 characters), with their chapter and page or slide. It explains from the teacher's
  own notes, in their terms, and says where to look. **Ask Peer** on a file starts a chat about it
  (key ideas, then two quick questions), and *Help me write it* uses the material too. Old .ppt files
  and scanned PDFs without text are still shared, but Peer can't read them (save as .pptx, or use a PDF
  with real text). Files are kept in the database like submissions, so keep an eye on Supabase's free
  500 MB.
- Only the class's teachers and students can download a file, always as a download. A student's
  download counts as activity in their engagement.

## New tasks: told in Peer, with study material and help writing

- **Notifications when a teacher sets something:** students with notifications on get a push straight
  away ("New assignment from Ms Rao: Sets and relations problem set (Discrete Structure), due Saturday
  05 Dec, 17:00. Open Peer for study material and help getting started. You've got this."). Inside
  Peer, every student is also told once (on any device) the next time they open it, or within a minute
  if it's already open: a note "New assignment from Ms Rao" saying when it's due, an encouraging word on
  how to start, **study material to start from** (4 links), **Help me write it** (*Help me prepare* for
  a test) and *Open Plan*. If Peer is in a background tab and push isn't on, a system notification
  says the same. Open tasks set in the last 14 days count, so a student who joins late still hears about
  them. Class events are told without material; things classmates share aren't announced.
- **Study material** (also under *Study material* on each teacher task in *Plan*): Groq picks 3-5 topics
  to read up on and a tip on starting, once per task, from its title, paper
  and the teacher's notes (no student data), and Peer keeps the answer for the whole class. The links
  are search links on free sites built from those topics: YouTube lectures, the NPTEL course for the
  paper, GeeksforGeeks, and Wikipedia for each topic. No books are suggested, and the AI never makes
  up a URL. Offline, the material comes from the task's own title (and is looked up again once Groq is
  back).
- **Help me write it** opens Chat and asks Peer (Groq) about the assignment, with its paper, due date and
  the teacher's notes: what it should cover, how to structure it and where to start. *Help me prepare*
  does the same for a test. **Check my draft with Peer** (in the Submit box) sends what the student has
  written so far for feedback on what's good, what's missing and what to improve. As in all of Peer's
  chats, it guides the student and teaches the method rather than writing graded work for them.

**Optional, not shown in the app:** the `extension/` folder holds *Peer Focus*, a Chrome/Edge
extension that can name the sites (Instagram, YouTube, games...) and notify on every switch to one of
them. It needs installing in Developer mode, so the app no longer offers it; its server routes
(`/api/ext/...`, `/extension.zip`) and tests are kept in case you want it later.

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

**On phones.** Every notification Peer shows (focus timer, deadlines, "come back to Peer", new
homework, pushes) goes through its service worker (`/firebase-messaging-sw.js`), because phones don't
allow notifications any other way. That works without Firebase too, while Peer is open.
- **Android:** Chrome over HTTPS (the Vercel address, not `http://192.168…`). Tap *Turn on
  notifications* and allow them.
- **iPhone and iPad (iOS 16.4 or later):** Safari gives websites no notifications. Add Peer to the
  Home Screen first (*Share → Add to Home Screen*), open it from there, then tap *Turn on
  notifications*. Peer says so on the Plan page when it's opened in Safari on an iPhone.

### 4. Vercel (hosting)

Vercel has none of the files on your computer, so everything from `.env` goes into the project's
**Settings → Environment Variables**: `PEERBOT_SECRET_KEY`, `SUPABASE_DB_URL`, `SUPABASE_DB_PASSWORD`,
`GROQ_API_KEY`, `GROQ_MODEL` and the `FIREBASE_...` settings. Then **Redeploy**. Without them the app
can't start (500 FUNCTION_INVOCATION_FAILED).
- **`FIREBASE_SERVICE_ACCOUNT`:** on Vercel, paste the **whole contents** of
  `firebase-service-account.json` as its value (not the file name). Peer accepts either.
- **`CRON_SECRET`:** any long random text. `vercel.json` has Vercel call `/api/cron/reminders` once
  a day at 13:00 UTC (18:30 in India), which sends the deadline reminders and the evening nudge; Vercel
  sends this secret with the call, and the endpoint refuses anyone without it. The free (Hobby) plan
  allows one run a day, so "due within the hour" pushes only come from a computer running
  `python app.py`, which checks every minute.
- **Time zone:** Vercel's clock runs on UTC; Peer switches it to India Standard Time there, so due
  dates, "today" and the 6 pm nudge match the college. Another zone: set `PEERBOT_TIMEZONE` (a POSIX
  TZ value such as `IST-5:30`).
- Pushes when a teacher posts homework or marks are sent before the page gets its answer on Vercel
  (a second or so), since Vercel stops the app as soon as it has answered.
- **"Come back" reminders on phones** (Screen time, above) need a check every few seconds while a
  student is away, and Vercel's own cron runs only once a day. So a job in the Supabase database calls
  `/api/cron/away` every 10 seconds, **only when a reminder is due** (the `away_open` table says when),
  with the same `CRON_SECRET`, kept in Supabase Vault. Run once in Supabase's **SQL Editor**, with your
  secret in place of `CRON_SECRET_VALUE`:

  ```sql
  create extension if not exists pg_cron;
  create extension if not exists pg_net;
  select vault.create_secret('CRON_SECRET_VALUE', 'peer_cron_secret');
  select cron.schedule('peer-away-reminders', '10 seconds', $$
    select net.http_get(
      url := 'https://ai-chatbot-peer.vercel.app/api/cron/away',
      headers := jsonb_build_object('Authorization', 'Bearer ' ||
        (select decrypted_secret from vault.decrypted_secrets where name = 'peer_cron_secret')),
      timeout_milliseconds := 20000)
    where exists (select 1 from public.away_open where next_at <= extract(epoch from now()))
  $$);
  -- the job keeps a log of every run: keep only the last day of it
  select cron.schedule('peer-cron-log-cleanup', '17 3 * * *',
    $$ delete from cron.job_run_details where end_time < now() - interval '1 day' $$);
  ```

  To stop it: `select cron.unschedule('peer-away-reminders');`. A computer running `python app.py`
  needs none of this: it checks every 10 seconds by itself.

## How the 15 functions are implemented

| # | Function (from the document) | Where | How |
|---|---|---|---|
| 1 | Answering academic queries | Chat | The AI explains step by step and checks understanding with a follow-up question; it answers from the teachers' uploaded study material when that covers the question |
| 2 | Personalised study guidance | Chat, Planner | Each turn includes a learner snapshot (subjects, marks, goals, learning style, deadlines); generated study plans |
| 3 | Monitoring learning activities & interaction patterns | `analytics.activity_summary` | Logs visits, chats, study sessions, posts and task completions; active days, peak hour, daily minutes |
| 4 | Reminders for assignments, exams, schedules | Planner + Firebase | Due-soon/overdue badges, nudges, and push notifications 24 h and 1 h before deadlines |
| 5 | Motivational messages | Note on each visit, submissions, Chat sidebar, evening push | A note every time Peer is opened (greeting, a new line each visit, what matters today); praise for on-time submissions and kind words for late ones; quote of the day; praise for streaks and targets |
| 6 | Healthy digital habits | Focus tab | Time away from Peer on other sites or apps noticed automatically against a healthy daily limit, encouraging reminders that say how long and point back to pending work, daily habit tips, late-night wind-down nudge |
| 7 | Peer discussions & collaborative learning | Discuss tab | Topic threads; "Ask Peer to join in" adds a post that corrects misconceptions and invites quieter students |
| 8 | Self-regulated learning & time management | Planner, Focus | Goals, daily targets, study blocks, Pomodoro timer, AI study plans |
| 9 | Recommending resources | Resources tab | Khan Academy, MIT OCW, OpenStax, YouTube and Wikipedia links for weak subjects, preferred format first |
| 10 | Adaptive interventions | How it's going → What to do next | Each risk factor maps to one concrete action with a link to the right tab; students see the top two, with the plain reason |
| 11 | Tracking progress & performance | How it's going tab | Kept short for students: one sentence on the week, days they showed up, minutes studied, average mark, tasks done, a daily study chart, *Done this week* (each task ticked off or submitted, and whether it was on time) and their marks with teachers' remarks |
| 12 | Identifying reduced participation & academic risk | `analytics.risk_assessment` | Weighted rules (inactivity, falling study time, overdue work, low or declining scores, distraction, screen time) give a low/moderate/high level, with the evidence shown |
| 13 | Nudging toward positive behaviour | Sidebar, push | Short, specific, positive prompts (start small, weakest subject first, protect the streak) |
| 14 | Concentration & fewer distractions | Focus tab | Timed focus sessions, a distraction counter, automatic breaks, distractions-per-25-min metric |
| 15 | 24-hour support | Whole app | Always available; falls back to offline answers if the AI service is unreachable |

## Engagement score (0–100, last 7 days)

Students don't see this score or its breakdown; it feeds the risk level and the teacher's class list.

| Component | Points | Measure |
|---|---|---|
| Active days | 30 | days with any learning activity / 7 |
| Study time | 30 | minutes studied / (daily goal of 120 min × 7) |
| Task completion | 20 | share of tasks completed (30 days) |
| Interaction | 10 | chats + discussion posts (10 = full marks) |
| Focus quality | 10 | fewer distractions per 25 minutes scores higher |

All risk thresholds are in `THRESHOLDS` at the top of [analytics.py](analytics.py).

## Files

| File | Purpose |
|---|---|
| `app.py` | Flask server, JSON API, `.env` loading, demo class (`--demo`) |
| `auth.py` | Sign-up, sign-in, class codes, password hashing, teacher-only checks |
| `syllabus.py` | The classes and semesters in Create Class, and the BCA / BCA (AI & ML) syllabus papers suggested as subjects (BCU SEP) |
| `bot.py` | Groq integration (plus optional Claude), learner context, offline responder |
| `database.py` | Supabase/PostgreSQL or SQLite storage; one set of SQL for both |
| `notifications.py` | Firebase Cloud Messaging: device tokens, reminder scheduler, service worker |
| `analytics.py` | Monitoring, progress, risk, nudges, interventions, motivation, resources |
| `screentime.py` | Time away from Peer and its reminders; the optional Peer Focus extension's linking, time per site and nudges |
| `encourage.py` | The note on each visit, praise for on-time submissions, kind words for late ones, the "New assignment from..." note |
| `guides.py` | Study material for a teacher's task: topics from Groq (kept per task), links to free material |
| `materials.py` | Teachers' uploaded study material: text from PDFs and PowerPoints, and the passages Peer gets for each question |
| `extension/` | Optional Peer Focus browser extension (not offered in the app): site list, time counting, popup |
| `templates/index.html`, `static/` | Single-page interface (sidebar on computers and iPads; tab bar, navigation bar and More sheet on phones) |
| `templates/login.html`, `templates/_head.html` | The welcome page and the student and teacher sign-in pages; the shared `<head>` (Home Screen icon, safe areas) |

## Research and privacy notes

- With Groq on, chat messages and a learner snapshot (name, subjects, marks, deadlines) are sent
  to Groq's servers. With Supabase on, all records are stored in your Supabase project. Mention
  both in your ethics application and consent form, and consider pseudonyms in the Profile.
- To pick study material, each teacher task's title, paper and notes are sent to Groq once (no student
  data). A student's *Help me write it* and *Check my draft* messages go to Groq like any chat message.
- While Peer is open, it records when a student leaves it and for how long (never which site), and
  shows them reminders. Describe this in the consent form, including that teachers see only the
  "high screen time" risk signal.
- Prototype limits: one learner per installation (no logins), and the risk rules are transparent
  heuristics rather than a validated model.
