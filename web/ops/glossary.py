"""The glossary on SimexOS Mail's help page (views_inbox.guide, practice.help_card): the terms and
acronyms people meet in the exercise. ExCon edits it on the Practice page (Setting `glossary`,
one "TERM: what it means" per line); empty = DEFAULT, a generic list of humanitarian and UNDAC
terms (general public knowledge, never scenario content)."""

from . import conf

DEFAULT = """\
3W: Who does What Where: a table of which organisations work in which sectors and places, to spot gaps and overlaps.
4W: Who does What, Where and When: a 3W with dates.
AAR: After-Action Review: a short look back at what went well and what to improve.
Cluster: A group of humanitarian organisations working in one sector (health, shelter, WASH...), with a lead agency.
CMCoord: Humanitarian civil-military coordination: how humanitarians and the military work side by side.
CCCM: Camp Coordination and Camp Management.
CERF: Central Emergency Response Fund: the UN's fund for rapid response.
EMT: Emergency Medical Team.
EOC: Emergency Operations Centre: where the government runs its response.
ERC: Emergency Relief Coordinator: the head of OCHA.
ExCon: Exercise Control: the team that runs the exercise and plays everyone you write to.
Flash Appeal: A first funding request for a sudden emergency.
HC: Humanitarian Coordinator: the most senior UN humanitarian official in the country.
HCT: Humanitarian Country Team: the HC with the heads of UN agencies, NGOs and the Red Cross / Red Crescent.
HNS: Host Nation Support: what the affected country does to receive international help.
IDP: Internally Displaced Person: someone forced from home who has not crossed a border.
Inject: A message or event ExCon sends to move the exercise on.
INSARAG: International Search and Rescue Advisory Group.
LEMA: Local Emergency Management Authority: the national or local authority in charge of the response.
MIRA: Multi-Cluster/Sector Initial Rapid Assessment.
NFI: Non-Food Items: blankets, jerrycans, kitchen sets, hygiene kits...
OCHA: UN Office for the Coordination of Humanitarian Affairs.
OSOCC: On-Site Operations Coordination Centre: the hub where international responders coordinate with each other and the LEMA.
Persona: A person or organisation in the exercise, played by ExCon (sometimes with SimexOS AI).
RC: Resident Coordinator: the head of the UN in a country.
RDC: Reception and Departure Centre: where arriving international teams register, usually at the airport.
SAR: Search and Rescue.
SIMEX: Simulation Exercise.
Sitrep: Situation report: a regular, short update on the situation, the response and the needs.
UCC: USAR Coordination Cell: part of the OSOCC that coordinates the search and rescue teams.
UNDAC: United Nations Disaster Assessment and Coordination: the team deployed in the first days of a disaster.
UNDSS: UN Department of Safety and Security.
USAR: Urban Search and Rescue.
VOSOCC: Virtual OSOCC: the online platform where responders share information before and during a deployment.
WASH: Water, Sanitation and Hygiene.
"""


def parse(text):
    """[(term, meaning)] from "TERM: meaning" lines (a line without a colon is a term alone),
    sorted by term."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        term, _, meaning = line.partition(":")
        if term.strip():
            out.append((term.strip()[:80], meaning.strip()[:600]))
    return sorted(out, key=lambda t: t[0].lower())


def text():
    """The glossary as ExCon edits it (the default list until they change it)."""
    return conf.get("glossary") or DEFAULT


def terms():
    return parse(text())
