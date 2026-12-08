# Kenya SIMEX: system feedback, and next steps (SimexOS)

Sources:
- the Kobo form "SIMEX Mail – System feedback" (16 responses, 30 Nov – 7 Dec 2026; anonymous, contact emails left out here; one respondent's three voice notes transcribed in Kobo);
- the UNDAC refresher planning call (Belgium), 4 Dec 2026;
- the roadmap idea list ("HUMEX OPS", 30 Nov 2026).

Issues are tracked in the Linear project **SimexOS** (the proposed new name of the system), DEV-3597 – DEV-3631.

## 1. Survey results

**Respondents:** 11 participants, 2 team leaders, 3 ExCon / persona desk. Device: 10 laptop, 5 both, 1 phone.

| Question | Result |
|---|---|
| Overall, how well SIMEX Mail supported your work (1–5) | mean **4.4**: 7 × 5, 8 × 4, 1 × 3 |
| Getting started: sign-in, QR code, phone setup (1–5) | mean **4.6**: 10 × 5, 5 × 4, 1 × 3 (desk) |
| Compared with ordinary email (participants and leaders, n = 12) | 4 easier, 6 about the same, 2 harder |
| Usefulness of the SIMEX AI tools (leaders and desk, n = 5) | 3 × 5, 1 × 4, 1 didn't use them |

### What worked
- A separate exercise mailbox, apart from work and personal email: "keeping learning independent, organized and manageable", "no commercials or spam, and no clutter".
- It was simple and easy to open and use.
- The shared and personal inboxes helped people spot unread mail. (Other respondents found the same split confusing; see below.)
- The support team was responsive, and features added during the exercise were noticed: the answer arrow, tags, filters.
- Regular situation updates kept people informed and helped them brief their teammates (voice note).
- The AI-proposed replies were "useful and quite fast" (team leader). The desk said SIMEX AI helped it keep track of all injects and answer questions while playing several roles.

### What didn't work, and the requests
| Theme | Respondents | Issue |
|---|---|---|
| Team inbox and own mailbox were confusing: the same mail twice, "would have preferred one single account" | 4 | DEV-3605 |
| Hard to see who had already answered, especially from an own mailbox; keeping others in the loop | 2 | DEV-3606 |
| No offline use; poor connectivity (one team fell back to Signal); asked for an app like Outlook | 3 | DEV-3609, DEV-3610, DEV-3630; Messenger offline DEV-3631 |
| A minimised draft closed into Drafts on navigating | 1 | DEV-3611 |
| No signature (formatting has shipped since) | 1 | DEV-3612 |
| PDF preview instead of downloading | 1 | DEV-3613 |
| Better search, by category | 2 | DEV-3614 |
| Switch profiles without a second browser | 1 | DEV-3615 |
| An easier password | 1 | DEV-3616 |
| Get familiar with the system before the SIMEX (during the DEX); explain the terms used | 2 | DEV-3607 |
| An AI persona mixed up participants' names (four teams at once, names used face to face) | 1 (desk) | DEV-3617 |
| Several urgent emails within a short time | 1 | DEV-3618 |

Asked for and shipped since, or during the exercise: forwarding with the original and its attachments, calendar, tags and labels, filters, formatting (rich mail), chat (SIMEX Messenger), one view of every file (Files).

### Scenario feedback rather than system feedback (for ExCon)
From the transcribed voice notes: the data that came in was incomplete, so teams found it hard to collate. Some participants were new to the tools and the terms, and a better shared understanding of those terms would help them "decode the information". This belongs to the scenario design for the IM and ANA activities. It also feeds DEV-3607 (a glossary) and DEV-3624 (dataset-style releases).

## 2. UNDAC refresher, Belgium (planning call, 4 Dec 2026)

- A tabletop SIMEX with **4 teams**. It ends **daily at 17:00**, with a daily wrap-up. Faculty on site **12–19 Jan 2027**. OCHA covers accommodation and food. Josh, or a trained colleague, attends to support the system.
- **Decision:** the system's main focus moves to **monitoring learning objectives and outputs** instead of scheduling injects. The faculty runs independent learning activities: an initiating email, outputs to watch, and learning reports that draw on mentor feedback. Persona desks work as in Kenya.
- **Decision:** add **Drive-style product management**, to track the deliverables teams produce and support evaluation.
- **Five thematic areas**, each with focal points who run its learning activities. Learning objectives and activities are still being written; IM and ANA just added 10 more.
- Each team has a **team trainer**, a bridge between the team and ExCon. Trainers enforce meeting attendance, handle missed meetings and track deliverables.
- Daily summaries are structured differently from day to day, on request.
- Scenario timeline v3, in the shared drive: column C has scenario developments, column G participant outputs.
- Next steps: confirm the dates for the trip; review the scenario documents before the next call (Mon 14 Dec, 15:00 Bangkok).

| Need | Issue |
|---|---|
| Learning objectives and activities, monitored per team | DEV-3597 |
| Products: a shared drive per team for deliverables | DEV-3598 |
| Import the scenario timeline v3 | DEV-3599 |
| Team trainer role | DEV-3600 |
| Thematic areas and focal points | DEV-3601 |
| Mentor feedback and learning reports | DEV-3602 |
| Daily cycle (17:00 end) and daily wrap-ups | DEV-3603 |
| Deployment, data and on-site support | DEV-3604 |
| Rename to SimexOS | DEV-3608 |

## 3. Roadmap ideas

| Idea | Issue |
|---|---|
| Participant and persona memories | DEV-3619 |
| Chat between team members (shipped: Messenger); AI bots such as a smart interviewer | DEV-3620 |
| Record phone calls and meetings, and transcribe them | DEV-3621 |
| Photos of the OSOCC | DEV-3622 |
| Drive-style product space | DEV-3598 |
| A ChatGPT-style assistant for participants | DEV-3623 |
| Simulated information portals in the style of ReliefWeb and HDX | DEV-3624 |
| A library of stories and curveballs, script writers, a story composer | DEV-3625 |
| Person, family and block characteristics that change over time | DEV-3626 |
| A live map of population and affected areas | DEV-3627 |
| Click the map to inject an event that ripples through the stories | DEV-3628 |
| Interfaces and relationships between organisations, government and stakeholders | DEV-3629 |
| One view of all documents sent through every channel (shipped: Files) | — |
| Team inboxes optional | DEV-3605 |
| Fully offline | DEV-3609 (Mail), DEV-3631 (Messenger), DEV-3630 (local server) |
