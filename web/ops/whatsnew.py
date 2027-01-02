"""What's new: a short note on each new feature for the people it concerns (participants,
team leaders, the persona desk, role players, ExCon), in the notifications drawer of every
base template (templates/ops/_whatsnew.html, static/ops/whatsnew.js). The drawer never opens by
itself: a small star on its button says there is something new, and opening it marks the
notes seen (WhatsNewSeen); they stay listed.

Adding an entry to ENTRIES is the release note: add one, newest first, for any change people
will notice. key never changes once shipped (it is what "seen" remembers)."""

from datetime import date

from .access import desk_of, is_excon, leader_of, participant_of, rp_of

PARTICIPANT, LEADER, DESK, RP, EXCON = "participant", "leader", "desk", "rp", "excon"
MAIL = {PARTICIPANT, LEADER, DESK}  # everyone who writes in SimexOS Mail
EVERYONE = {PARTICIPANT, LEADER, DESK, RP, EXCON}
SHOWN = 8  # notes listed in the drawer (the newest)

ENTRIES = [
    {"key": "2027-01-one-app", "date": date(2027, 1, 2), "who": {EXCON},
     "title": "One SimexOS app on the home screen",
     "body": "People can add a single app, **SimexOS**, to their phone in place of Mail, Messenger and the Assistant one "
             "by one: it opens on their apps and gets the alerts of all of them. It is off until you tick it under "
             "**Settings → Phones**; untick it to go back."},
    {"key": "2026-12-assistant-sources", "date": date(2026, 12, 27), "who": {PARTICIPANT, LEADER},
     "title": "Open what the Assistant read",
     "body": "Under an answer, the Assistant's sources from your mail and your team's Drive now open too, like "
             "the web pages, and those that open come first."},
    {"key": "2026-12-names-not-codes", "date": date(2026, 12, 27), "who": {EXCON},
     "title": "Names in place of codes",
     "body": "The Log and Compose name the people, teams and personas a message went to, and say **Follow-up** "
             "or **SimexOS Mail** in words. On an inject, the sender's list and its username box always say the "
             "same. After a follow-up or an invitation, the green line is repeated beside the form and names "
             "the team. Pacing shows when an inject really went."},
    {"key": "2026-12-drive-attach", "date": date(2026, 12, 27), "who": {PARTICIPANT, LEADER},
     "title": "Attach a file from the Drive",
     "body": "When you write a message, **From the Drive** (beside the paper clip) attaches one of your team's "
             "Drive files without downloading it first. In the Drive, a file's menu has **Send by mail**. On a "
             "narrow screen the tabs that don't fit are under **More**."},
    {"key": "2026-12-usability-2", "date": date(2026, 12, 27), "who": {EXCON, DESK},
     "title": "Clearer lists and labelled forms",
     "body": "People & logins and Senders name every box, and **delete** stands apart from the other buttons. The "
             "Injects list opens at the **next to send**. On the persona desk a row shows its three most important "
             "tags (the rest behind **+n**), and tabs that don't fit are under **More**. Replies counts an inject a "
             "team answered as read. A form that is refused (a wrong confirmation, nobody ticked) comes back with "
             "what you typed and the reason beside its button; after a send the desk says as whom and to whom."},
    {"key": "2026-12-usability", "date": date(2026, 12, 27), "who": {EXCON, DESK},
     "title": "Nothing typed is lost, and the desk asks before a slip",
     "body": "On an inject's page, **Schedule**, **Send test** and **Send to participants** now save what you typed "
             "first, and leaving a page with unsaved changes asks. On the persona desk, sending as a different persona "
             "than the team wrote to, or without a subject, asks first; **No reply needed** names the conversation and "
             "offers **Undo**. Mail rows can be reached with Tab and opened with Enter."},
    {"key": "2026-12-run-by-voice", "date": date(2026, 12, 27), "who": {EXCON, DESK}, "demo": False,
     "title": "Run the exercise from your AI app",
     "body": "Connect your own AI app (Claude, ChatGPT) to SimexOS and ask it what needs attention, read an inject "
             "or a team's message, and answer as a persona by mail or in Messenger; ExCon can also write, schedule and "
             "send injects, send follow-ups, move role plays and notify people's phones. It does "
             "only what your login allows, and reads you exactly what will go to whom before anything is sent. "
             "ExCon: **Injects → Websites → AI apps**, tick **may also run the exercise**. The manual has the rest."},
    {"key": "2026-12-excon-look", "date": date(2026, 12, 27), "who": {EXCON},
     "title": "A plainer look for ExCon's pages",
     "body": "ExCon's pages now look like the SimexOS website: the same type, a white top bar, flat cards and tables. "
             "A state is a word or a tag, no longer a coloured edge down the side of a box. Tick boxes with a link in "
             "their text (Settings) read as one sentence again. Nothing moved: every page and button is where it was."},
    {"key": "2026-12-assistant-use", "date": date(2026, 12, 27), "who": {EXCON},
     "title": "How the teams use the Assistant",
     "body": "**Dashboard → Assistant** has a new part, **How it is used**: whether people open the sources of "
             "an answer, copy or download it, rate it (participants now have **Helpful** / **Not helpful** under "
             "each answer), follow up, and how close the message they then send to a persona is to what the "
             "Assistant wrote. **Signs to look at** lists what is worth raising in the debrief. Signs, not proof; "
             "recorded from today on."},
    {"key": "2026-12-hardening", "date": date(2026, 12, 25), "who": {EXCON},
     "title": "Email from unknown addresses stays unmatched",
     "body": "An email to a persona from an address that is nobody's on the roster, and that isn't an answer to one "
             "of our emails, is no longer guessed onto a team: it is listed in **Replies** as unmatched, isn't shown "
             "to the persona desk and gets no AI persona answer. Check People & logins has each participant's "
             "address. Also: **Download backup** is now a button, and spreadsheet exports write anything that looks "
             "like a formula as text."},
    {"key": "2026-12-review", "date": date(2026, 12, 23), "who": {EXCON},
     "title": "A round of fixes before the next exercise",
     "body": "New logins get longer passwords (three words and four digits), and a username is locked for 10 minutes "
             "after 10 wrong passwords: the QR code on the slip still works. A person with mail or other records "
             "can't be deleted (make them inactive). A document removed from or replaced on an inject stays as it "
             "was in mail already delivered. An AI persona's answer that is overdue (SimexOS AI off or over its "
             "budget) now shows in the desk's **Needs attention**. Start afresh no longer risks a rehearsed email "
             "inject being skipped the next day, and a backup taken mid-exercise restores. The manual has the rest."},
    {"key": "2026-12-desk-memory", "date": date(2026, 12, 10), "who": {DESK},
     "title": "What the persona remembers, beside the conversation",
     "body": "At the top of each conversation, **What … remembers of Team A** (click it to open) gives the persona's "
             "memory of that team: who you've been dealing with and their names, what the persona told them and "
             "promised, what they asked for, and the tone. Read it before you answer as a persona someone else played."},
    {"key": "2026-12-recordings", "date": date(2026, 12, 10), "who": {RP, EXCON},
     "title": "Record calls, VTCs and meetings",
     "body": "When ExCon turns it on (Role play & learning → **Recordings**), each sitting has **● Record**: read the "
             "notice to the team, tick that you told them, and record from your phone. It is transcribed and goes to "
             "ExCon only. Team trainers record their team's meetings the same way."},
    {"key": "2026-12-memories", "date": date(2026, 12, 10), "who": {DESK, EXCON},
     "title": "Personas remember each team",
     "body": "Each persona now keeps a memory of each team: who it deals with and the names they go by, what it told "
             "them and promised, what they asked for, and the tone. SimexOS AI updates it after each exchange; AI "
             "personas, Suggest a reply and AI chat read it. ExCon reads and corrects it: AI personas → **Memories**."},
    {"key": "2026-12-signatures", "date": date(2026, 12, 10), "who": {PARTICIPANT, LEADER, DESK, EXCON},
     "title": "Email signatures",
     "body": "Set your signature once and it goes under every message, reply and forward you write: your initial at "
             "the top right → **Your signature**. With your own mailbox, the team's address and yours each have one, "
             "and changing From swaps it. On the persona desk, each persona's signature (set by ExCon on Senders) "
             "comes with its From."},
    {"key": "2026-12-pacing", "date": date(2026, 12, 10), "who": {EXCON},
     "title": "Pacing: too many urgent injects at once",
     "body": "Injects → **Pacing** shows how many injects reach each team hour by hour, and the bursts where more than "
             "3 needing an answer land within an hour (both numbers are yours to set). Injects in a burst get a "
             "**busy** flag on the list, and the Dashboard shows what's coming in the next hours."},
    {"key": "2026-12-web-tile", "date": date(2026, 12, 10), "who": {PARTICIPANT, LEADER, DESK},
     "title": "The websites in the app drawer",
     "body": "The app drawer (the grid at the top right) has **Web**: the exercise's websites, their start page and "
             "its search engine, one tap away."},
    {"key": "2026-12-web-reads", "date": date(2026, 12, 10), "who": {EXCON},
     "title": "Who read what on the websites",
     "body": "Pages opened, searches and documents downloaded on the websites by members and team leaders are now "
             "kept for the debrief: a site's page (Injects → Websites) shows **Read by the teams**, each person's "
             "activity has **Websites**, and the team reports get the figures."},
    {"key": "2026-12-assistant", "date": date(2026, 12, 9), "who": {PARTICIPANT, LEADER, EXCON},
     "title": "The Assistant: your AI helper",
     "body": "A new app in the app drawer (the grid at the top right): **Assistant**. Ask SimexOS AI anything, as you "
             "would ChatGPT on a deployment: it searches the exercise's websites, reads the files you attach, your "
             "team's Drive and your mail, and drafts documents you download as Word or save to your Drive. ExCon can "
             "read the chats. (Shown once ExCon turns it on: Dashboard → Assistant.)"},
    {"key": "2026-12-excon-side-menu", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "The menu moved to the side",
     "body": "ExCon's pages are now in a **side menu** on the left, in groups that fold: Run the exercise, Teams, "
             "Analysis, Role play & learning, Scenario content and Setup. Pages that were only buttons on another "
             "page (Meetings, Files, Network, Reports, the Library, Websites, Practice...) have their own place in it. "
             "The group you are in stays open; the rest stay as you left them. On a small screen, **☰** opens it."},
    {"key": "2026-12-web-looks", "date": date(2026, 12, 9), "who": {PARTICIPANT, LEADER, DESK, EXCON},
     "title": "The websites' new look",
     "body": "The government portal looks like a government site now (its sections as cards, where you are on every "
             "page, the latest news), and ReliefWeb and HDX look more like the real ones, with filters you click. "
             "On the websites' start page, the top right has **Mail**, the app drawer (the grid) and your account, "
             "or **Sign in**."},
    {"key": "2026-12-simexos", "date": date(2026, 12, 9), "who": EVERYONE,
     "title": "A new name: SimexOS",
     "body": "The system is now called **SimexOS**, and its apps simply **Mail**, **Messenger**, **Calendar** and "
             "**Drive** (they were SIMEX Mail, SIMEX Messenger and so on). SimexOS AI is the new name of SIMEX AI, and "
             "on the persona desk ChatSIMEX is now **AI chat**. Nothing else changes: same addresses, same logins, "
             "and what you saved on your devices stays."},
    {"key": "2026-12-switch-login", "date": date(2026, 12, 9), "who": {LEADER, DESK, EXCON},
     "title": "Switch between your logins",
     "body": "Hold more than one login (team leader, persona desk, ExCon)? No need for a second browser: open the "
             "account menu (your initial at the top right in SimexOS Mail, your name in ExCon), choose **Add another "
             "login** and sign in. Both stay signed in on this device: switch with one click. **Sign out of all "
             "logins** when you leave a shared computer."},
    {"key": "2026-12-known-as", "date": date(2026, 12, 9), "who": {DESK, EXCON},
     "title": "SimexOS AI checks the names in its answers",
     "body": "When SimexOS AI writes as a persona (AI personas, **Suggest a reply**, **AI chat**) it now gets the "
             "team's roster and who wrote and signed each message, and its answer is checked: a name of someone in "
             "another team, or a greeting to a name it can't place, shows as **Name to check**. An AI persona's "
             "answer naming someone in another team waits for a person to send it. ExCon can add the names people "
             "go by (*known as*) on People & logins."},
    {"key": "2026-12-file-previews", "date": date(2026, 12, 9), "who": EVERYONE - {RP},
     "title": "Preview PDFs, pictures and documents",
     "body": "Click an attachment that is a PDF, a picture or a Word, Excel or PowerPoint file to see it over the page, "
             "without downloading it; **Download** is there too, and the arrow on the attachment still downloads it at "
             "once. Documents show their text only. The Drive's file page has **Preview**, and so do the Files lists."},
    {"key": "2026-12-better-search", "date": date(2026, 12, 9), "who": MAIL | {EXCON},
     "title": "Search by sender, date, label, files and who answered",
     "body": "The **search options** button at the right of the search box opens a form: from, to, subject, words, "
             "label, dates, has files, unread, starred and **answered** or not (by anyone in your team). Or type "
             "`from:ocha`, `label:\"Follow up\"`, `has:file`, `after:2026-03-05`, `answered:no` in the box. Search now "
             "also finds words inside attached documents, and the words found are marked in the list and the message."},
    {"key": "2026-12-practice", "date": date(2026, 12, 9), "who": {PARTICIPANT, LEADER},
     "title": "Practice, How SimexOS Mail works and a glossary",
     "body": "Before the exercise, ExCon may turn on **practice**: a few messages starting with \"Practice:\" to try "
             "SimexOS Mail with (open a file, reply, search). Nothing counts, and it is cleared before the exercise. "
             "**Help** (the question mark at the top) now opens with a short **How SimexOS Mail works** and a "
             "searchable **glossary** of the terms used in the exercise (OSOCC, 3W, sitrep...)."},
    {"key": "2026-12-practice-excon", "date": date(2026, 12, 9), "who": {EXCON, DESK},
     "title": "Practice mode before the exercise",
     "body": "**Settings → Practice**: let the teams try SimexOS Mail during the DEX with three built-in practice messages "
             "from the practice persona (no live arming), answered by SimexOS AI or the persona desk, and see who has "
             "tried it. Start afresh clears it all. The same page edits the glossary on SimexOS Mail's Help page."},
    {"key": "2026-12-compose-dock", "date": date(2026, 12, 9), "who": MAIL,
     "title": "Drafts stay open while you read your mail",
     "body": "Minimise a message you are writing and go on reading: it stays at the bottom of the screen, "
             "on every page of your mailbox, with its attachments and pictures, until you send or close it. "
             "Write several at once, side by side. A reply you leave goes with you and is back under its "
             "conversation when you open it again."},
    {"key": "2026-12-light-mode", "date": date(2026, 12, 9), "who": MAIL,
     "title": "Light mode, for a slow connection",
     "body": "At the bottom of the left-hand menu, **Light mode** saves data: pictures in messages load only when you "
             "tap **Show pictures**, nothing is downloaded ahead and new mail is checked less often. Sending with "
             "attachments now shows how far it has got, and tries again by itself if the connection drops."},
    {"key": "2026-12-trainers", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "Team trainers, attendance and mentor feedback",
     "body": "Give a person the role **Team trainer** (People & logins) and their team: their login opens a trainer's "
             "page in SimexOS Mail with the day's meetings (mark attendance; a missed one notifies you), the team's "
             "learning activities and products, feedback and messages to the team or to you. Each team has a "
             "**learning record** (Learning), and its end-of-exercise report a section by learning objective."},
    {"key": "2026-12-learning", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "Learning: objectives, activities and thematic areas",
     "body": "The **Learning** tab follows each team through the learning activities: prompted, in progress, output "
             "delivered, assessed, with what is late in red, by objective or by activity, for every thematic area or one. "
             "Set them up in **Setup**, one by one or from a spreadsheet you can upload again and again. Teams link "
             "their Drive products to an activity's outputs; focal points and mentors give feedback from any phone."},
    {"key": "2026-12-days", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "Exercise days, with a wrap-up report each evening",
     "body": "**Dashboard → Exercise days**: set the days and their hours (08:30–17:00). Outside them nothing automatic "
             "happens: scheduled injects wait for the next morning, AI personas answer then, no reminders or waiting "
             "notices, and the simulation clock can stop too. Each day has its figures by team and a wrap-up report "
             "SimexOS AI writes to that day's own instructions."},
    {"key": "2026-12-who-answered", "date": date(2026, 12, 9), "who": {PARTICIPANT, LEADER, EXCON},
     "title": "See who in your team answered",
     "body": "A conversation someone in your team answered shows who on its row and at the top, and whether they "
             "wrote from the team's address or their own. In **My mail** a teammate's answer is in the conversation too, "
             "team mail is marked **Team**, and the filters **Answered by the team** and **Nobody answered yet** find "
             "what still needs an answer. When a teammate is writing an answer you see their name. ExCon can now give "
             "each member **one mailbox** (Settings): My mail only, with the team's mail in it."},
    {"key": "2026-12-drive", "date": date(2026, 12, 9), "who": {PARTICIPANT, LEADER, EXCON},
     "title": "Drive: your team's shared files and products",
     "body": "The **Drive** tab is your team's shared space: folders, files and every version of each, with who changed "
             "what. Upload or drop files there; one with the same name becomes a new version. **Mark as a product** what "
             "your team hands in (situation reports, assessments, maps). ExCon reads each team's Drive and may comment on "
             "a file (**Team inboxes → Drive**)."},
    {"key": "2026-12-new-exercise", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "A clean app for the next exercise",
     "body": "**Settings → New exercise** deletes everything but ExCon's own logins (the Settings too, if you ask), "
             "so the next exercise starts from nothing on the same app. Download a backup and a database dump first."},
    {"key": "2026-12-web-editing", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "Write the websites here, or from your AI app",
     "body": "On **Injects → Websites**, open a site to add and edit pages (Markdown), upload pictures and documents, "
             "change its menus, or make a new site. New pages are drafts until you publish them, and every change "
             "can be undone. Or make a key under **AI apps** and let Claude or another AI app do it through MCP."},
    {"key": "2026-12-web-start", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "A start page for the websites, with a search engine",
     "body": "The websites' own address opens like a browser's new tab: a search engine over all the sites and a "
             "bookmark for each, every site at /<key>/ under it. One password opens every site that has it. Two new "
             "themes, in the style of ReliefWeb and HDX. Name the search engine on **Injects → Websites**."},
    {"key": "2026-12-websites", "date": date(2026, 12, 9), "who": {EXCON},
     "title": "The exercise's websites, in SimexOS",
     "body": "**Injects → Websites** runs the exercise's simulated websites (a government portal, news, reports or "
             "data sites), each behind a password you give the participants. Upload a site bundle exported from the "
             "exercise repository. Pages can wait for a time or an inject, and only ExCon sees them before that."},
    {"key": "2026-12-offline-mail", "date": date(2026, 12, 8), "who": MAIL | {EXCON},
     "title": "SimexOS Mail and Messenger work offline",
     "body": "What you open in SimexOS Mail is kept on your device, with the newest conversations of each list, so "
             "you can read it with no connection: a yellow bar says you're offline. Write and press **Send** as "
             "usual: the message waits in your **Outbox** and goes by itself as soon as you're back online. "
             "**Messenger** opens offline too, with your chats, and sends what you wrote when the connection is back; "
             "on a phone, tap a message for reactions and actions, or swipe it right to reply. "
             "Signing out deletes everything saved on the device."},
    {"key": "2026-11-messenger", "date": date(2026, 11, 27), "who": {PARTICIPANT, LEADER, DESK, EXCON},
     "title": "Messenger: chat inside the exercise",
     "body": "**Messenger** in the app drawer is chat, like WhatsApp: your team's room, direct chats, groups, "
             "replies, reactions, files and photos, with the people in the exercise too. On a phone, add it to "
             "the home screen: it is an app of its own, with its own alerts. Everything sent there is part of the "
             "exercise: ExCon, and for a team's chats its leader, can read it. The persona desk answers in its "
             "**Messenger** tab."},
    {"key": "2026-11-files", "date": date(2026, 11, 27), "who": {LEADER, DESK, EXCON},
     "title": "Every file in one list",
     "body": "The **Files** tab lists every file sent in the exercise: email, SimexOS Mail and Messenger, by team. "
             "Filter by direction, type, sender or inject, and open the conversation each came from."},
    {"key": "2026-11-db-dump", "date": date(2026, 11, 26), "who": {EXCON},
     "title": "The whole database in one download",
     "body": "**Settings → Database dump** downloads a `pg_dump` of the whole database as it is made, at a speed "
             "you choose (Gentle while SimexOS Mail is in use), to restore on your own machine for analysis and the "
             "debrief reports. **Download backup** now keeps everything, notifications and AI chat chats "
             "included, and a large backup can be restored from a terminal with `manage.py restore`."},
    {"key": "2026-11-mail-notes", "date": date(2026, 11, 25), "who": {LEADER, DESK, EXCON},
     "title": "Notes beside the mail, and SimexOS AI's reading",
     "body": "Open a conversation: a **Notes** panel on the right shows SimexOS AI's summary of it so far and, beside "
             "each email the team wrote, a verdict (Good, Fair, Poor) with a short comment such as *no body text, "
             "unprofessional subject line*, read again when a new email arrives. Click the comment button on an "
             "email to add your own note, like a comment in a document; the teams never see them. The **Notes** tab "
             "lists them all, and **Markdown** or **CSV** downloads them (one conversation with **Export** in its "
             "panel), to read or to give to an AI to analyse."},
    {"key": "2026-11-desk-received-sent", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Received, sent or an inject, at a glance",
     "body": "Click a persona or a team in the side bar: each conversation now says **Received** (a team or "
             "another persona wrote last) or **Sent** (the persona did). **All · Received · Sent** above the list "
             "shows only one way: what the teams wrote to that persona, or what it sent them. A purple **Inject** "
             "tag marks every conversation an inject started."},
    {"key": "2026-11-desk-scheduled", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Scheduled: AI persona answers before they go",
     "body": "SimexOS AI now drafts an AI persona's answer as soon as a team (or another persona) writes to it. "
             "**Scheduled**, in the side bar, lists every answer not sent yet; rows say *Kobo (AI) sends at "
             "12:23*, and **More filters → AI persona to answer** finds them in any list. At the foot of the "
             "conversation you can read the draft, edit it (your text is never rewritten), **Send now**, change "
             "the time, **Cancel the answer**, or **Answer it myself** (the draft goes into your reply). "
             "Persona mail to an AI persona shows it too."},
    {"key": "2026-11-desk-ai-answers", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Leave it to the AI persona",
     "body": "When a team writes to an AI persona that is going to answer, the conversation goes to **Later** "
             "with *AI persona answers at 14:20 · no reply needed*, and your devices aren't pinged. If the AI "
             "persona isn't answering that one, it stays in **Needs attention** and says so: answer it yourself."},
    {"key": "2026-11-network-filters", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Filter the Network map",
     "body": "On **Network**, **All teams** shows only the teams you tick (or one alone), **All messages** which "
             "kinds count (injects, answers, teams' mail, leaders', persona to persona) and **Personas** all, AI "
             "only, people only or none. **Find** a name to bring its dot to the middle. **Clear filters** shows "
             "everything again."},
    {"key": "2026-11-desk-only-mine", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Hear only of your own conversations",
     "body": "The **gear** at the top (next to the bell) has your own settings. Tick **Only my conversations** to "
             "get notifications, alerts and pushes only for conversations assigned to you or that you follow. "
             "Being given one, and your follow-ups, still come."},
    {"key": "2026-11-desk-all-teams", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "One message to every team",
     "body": "In **To**, pick **All teams** (or type it): a chip for each team but the Test team. Each team gets "
             "its own copy, as if written to it alone, and its reply is a conversation of its own. Remove the "
             "chips of teams it shouldn't go to."},
    {"key": "2026-11-desk-done-toolbar", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "No reply needed, from the toolbar",
     "body": "In an open conversation, the ✓ next to Delete marks it as needing no reply (and opens the next one "
             "waiting). Tick several rows in the Inbox and the same ✓ marks them all at once, on a phone too."},
    {"key": "2026-11-list-filters", "date": date(2026, 11, 25), "who": {PARTICIPANT, LEADER},
     "title": "Show only unread mail",
     "body": "Above the list, **Unread**, **Starred**, **Has files** and **Not replied** show only those "
             "conversations, with how many there are. Click again to see everything. They combine, and stay on "
             "while you search and move from one conversation to the next."},
    {"key": "2026-11-desk-filters", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Filter the desk's list",
     "body": "Above the desk's list: **Unread**, **Needs attention**, **Urgent**, **Mine**, **Nobody has it**, "
             "**Waiting 30 min+** and more, one click each. **More filters** picks personas, teams, who has a "
             "conversation, how long a team has waited, how recent it is and live or test traffic. The filters "
             "in use show as tags you can remove; bookmark a filtered list to come back to it."},
    {"key": "2026-11-persona-mail", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Personas can write to each other",
     "body": "Put another persona in **To**, with or without teams: it lands on the persona desk for them, and an "
             "**AI persona** in To answers on its own. With no team, no team sees it: try out an AI persona, or play "
             "partners talking among themselves. With teams in **Cc**, they read the whole exchange as background "
             "traffic and can join with Reply all. AI personas answering each other stop after 3 answers in a row. "
             "ExCon's **Compose** has **To other personas** for the same."},
    {"key": "2026-11-suggest-desk-mail", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Suggested replies stay consistent across teams",
     "body": "**Suggest a reply** now reads the persona's other conversations with the team, what the other "
             "personas have been saying to it, and what this persona already told the **other teams**, so a "
             "persona gives every team the same facts and positions and doesn't contradict itself. What another "
             "team asked or was told is never passed on: a fact taken from another team's mail is flagged under "
             "**Check before sending**."},
    {"key": "2026-11-desk-injects", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "See the injects coming up",
     "body": "The persona desk has an **Injects** tab (read-only): every inject by time, the next one "
             "highlighted, with the persona it comes from, who gets it and how. Open one to read it as each "
             "team will (names filled in), with its files, and, once sent, a link to each team's conversation. "
             "*Coming up*, *Sent* and *All*, by persona, team or words. Don't pass on an inject before it "
             "goes out. An inject in a conversation now links to it too."},
    {"key": "2026-11-persona-voice-role-play", "date": date(2026, 11, 25), "who": {DESK, EXCON},
     "title": "Personas sound like their role-play character",
     "body": "When a persona is also played face to face, by phone or VTC, **Suggest a reply** and "
             "**AI chat** now take their temperament, attitude and way of speaking from the role-play script, "
             "so the team meets the same person in the mail and in the room. It works whoever answers the mail, "
             "and whether or not anyone is assigned to play the role play yet. Facts still come only from the "
             "sittings the team has had. ExCon can link a role play to its persona(s) on the role play's page; "
             "otherwise it is found by the persona's name."},
    {"key": "2026-11-picture-size", "date": date(2026, 11, 24), "who": MAIL | {EXCON},
     "title": "Make a picture in your message smaller or bigger",
     "body": "**Click a picture** in the message you are writing to change its size: choose **Small**, "
             "**Medium**, **Large** or **Original size** in the bar over it, or drag its blue corner. "
             "**Remove** takes it out. New pictures now go in at a size that fits the message."},
    {"key": "2026-11-desk-copy-personas", "date": date(2026, 11, 24), "who": {DESK, EXCON},
     "title": "Copy other personas on a message",
     "body": "When you write as a persona to a team, you can now put **other personas in To or Cc** too "
             "(type their name or address). The team sees them on the message, and when it answers with "
             "**Reply all**, the answer reaches them as well. They get no copy of their own: the persona "
             "desk already has it. ExCon's **Compose** has a **Cc other personas** list for the same."},
    {"key": "2026-11-rich-mail", "date": date(2026, 11, 24), "who": MAIL | {EXCON},
     "title": "Formatting and pictures in your messages",
     "body": "Messages in SimexOS Mail can now have **bold**, *italics*, underline, colours, lists, quotes and "
             "links: use the formatting bar under the message (the **T** button shows or hides it) or the "
             "usual shortcuts (Ctrl+B, Ctrl+I, Ctrl+U, Ctrl+K for a link).\n\n"
             "To put a **picture in the text**, paste it, drop it on the message, or use the picture button "
             "beside the paper clip. Big photos are made smaller for you. Pictures stay in drafts, and go "
             "out in the email too when the exercise runs by email."},
    {"key": "2026-11-whats-new", "date": date(2026, 11, 24), "who": EVERYONE,
     "title": "What's new",
     "body": "New features are announced here, in the notifications drawer (the bell at the top). It opens "
             "by itself once when there is something new."},
]


def kinds(user):
    """Which audiences a login belongs to."""
    if not user or not user.is_authenticated:
        return set()
    out = set()
    if is_excon(user):
        out.add(EXCON)
    if desk_of(user):
        out.add(DESK)
    if leader_of(user):
        out.add(LEADER)
    if rp_of(user):
        out.add(RP)
    if participant_of(user):
        out.add(PARTICIPANT)
    return out


def for_user(user, entries=None):
    """{"notes": [{key, date, title, body, new}], "new": how many unseen} for a login, or None."""
    mine = kinds(user)
    if not mine:
        return None
    from django.conf import settings
    # An entry with "demo": False is about something the public demo has switched off.
    items = [e for e in (ENTRIES if entries is None else entries)
             if e["who"] & mine and (e.get("demo", True) or not settings.DEMO_MODE)][:SHOWN]
    if not items:
        return None
    from .models import WhatsNewSeen
    seen = set(WhatsNewSeen.objects.filter(user=user, key__in=[e["key"] for e in items]).values_list("key", flat=True))
    if settings.DEMO_MODE:  # a demo visitor is new to all of it: nothing is "new since last time"
        seen = {e["key"] for e in items}
    items = [{**e, "new": e["key"] not in seen} for e in items]
    return {"notes": items, "new": sum(1 for e in items if e["new"])}


def mark_seen(user, keys):
    from .models import WhatsNewSeen
    known = {e["key"] for e in ENTRIES}
    for k in set(keys) & known:
        WhatsNewSeen.objects.get_or_create(user=user, key=k)
