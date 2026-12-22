"""Read a pasted CV the way a person would: which job, which town, how much experience.

read(text, resolve) -> {"role", "role_from", "place", "level", "years"}; anything not clearly there is None, so the
agent asks instead of guessing. is_cv(text) says whether a message is a CV at all.

Where the job comes from, best first:
  target   'Looking for: Junior UX Designer', 'TARGET ROLE', 'applying for HR Assistant roles', 'moving into UX design'
  title    a job title near the top ('Rhys Pemberton, video editor, Falmouth'), never the person's own name
           ('Taylor Cook', 'Mason Baker')
  job      the current or most recent job in the work history
  summary  'I am a midwife who...', 'Support worker with 3 years experience'

No network, no LLM, no state. The CV text is never logged.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Callable

MAX_CHARS = 20000

# ------------------------------------------------------------------------------------------------ job titles
_NOUNS = set("""analyst engineer trainer controller developer designer nurse manager assistant teacher accountant scientist
consultant officer executive coordinator co-ordinator administrator technician technologist specialist writer marketer architect
researcher lawyer solicitor barrister paralegal receptionist chef driver carer advisor adviser programmer tester recruiter
editor producer pharmacist doctor physiotherapist therapist electrician plumber mechanic operative cleaner barista lecturer
professor tutor buyer planner surveyor director associate clerk bookkeeper copywriter photographer videographer animator
illustrator statistician economist midwife paramedic dentist pilot translator interpreter journalist reporter presenter
strategist representative carpenter joiner welder builder bricklayer roofer painter decorator plasterer tiler glazier
scaffolder gardener landscaper labourer laborer caretaker porter cook baker butcher waiter waitress bartender housekeeper
nanny childminder cashier attendant firefighter hairdresser barber stylist beautician counsellor counselor psychologist
psychiatrist optometrist optician radiographer sonographer dietitian dietician nutritionist surgeon physician hygienist
librarian archivist curator actuary auditor underwriter broker banker trader estimator inspector machinist fitter
installer biologist chemist physicist ecologist geologist microbiologist bioinformatician courier guard steward stewardess
picker packer supervisor practitioner operator sorter loader handler worker secretary merchandiser florist zookeeper
zoologist keeper groomer fundraiser agent negotiator coach instructor ranger warden farmer foreman leader educator
investigator modeller developer pathologist phlebotomist anaesthetist audiologist chiropodist podiatrist osteopath
dispenser matron sister partner fabricator sommelier concierge mixologist tailor seamstress jeweller artist musician dancer actor fellow
postdoc sre registrar bursar headteacher proofreader blogger dispatcher conductor crew""".split())
_LEVEL_UP = {"senior", "snr", "sr", "lead", "principal", "head", "chief", "group", "staff", "executive"}
_LEVEL_DOWN = {"junior", "jr", "trainee", "graduate", "grad", "apprentice", "student", "intern", "internship", "entry",
               "entry-level", "aspiring", "newly", "placement"}
_DROP_LEAD = set("""experienced enthusiastic reliable creative passionate qualified chartered licensed certified approved
professional dedicated motivated hardworking hard-working friendly current currently former self-taught freelance
self-employed relief bank agency temporary permanent part-time full-time part time full saturday sunday weekend evening
detail-oriented results-driven results-oriented driven commercially minded skilled talented organised organized strong
accomplished versatile dynamic adaptable highly fully proven successful ambitious caring compassionate multi drop
multi-drop working award-winning independent recent new local mobile best hands-on advanced seasoned conscientious
long-distance distance long versatile technical-minded confident practical bilingual based level junior jnr mid first younger next permanent permanant
mid-level midweight middleweight intermediate nurse-led acting interim deputy-acting contract casual seasonal night
nights day state one two three four five six several both contractors civilian""".split()) - {"state", "night", "day"}
_STOP = set("""a an the as at in with for of by from and or to my i im i'm am was is are been be have has had who which that
on our their his her this into looking seeking working worked role roles position job jobs work post posts any some
then now since still about over under more than years year yrs months via plus also not but so where when while we you
your it its no name address home mobile email tel phone currently both either""".split())
_KEEP_CAPS = {"IT", "UX", "UI", "HR", "QA", "PR", "HGV", "LGV", "SEN", "SEO", "BI", "AI", "ML", "PE", "ICT", "GP", "PA", "EA",
              "DEVOPS", "ESL", "EFL", "PPC", "CRM", "SAP", "NHS", "CNC", "CAD", "BIM", "MOT", "B2B", "IOS", "ICU", "A&E", "3D", "2D",
              "VFX", "R&D", "CGI", "TV", "SQL", "PHP", ".NET", "HSE", "EHS", "KS1", "KS2", "KS3", "KS4", "EYFS"}
_ABBREV = {"ta": "teaching assistant", "hca": "healthcare assistant", "rn": "registered nurse", "rgn": "registered nurse",
           "swe": "software engineer", "pm": "project manager", "hlta": "higher level teaching assistant",
           "gp": "GP", "ot": "occupational therapist", "lsa": "learning support assistant"}
# A subject or a kind of work with no job noun -> the job people do with it.
_DISCIPLINES = [
    (r"physiotherapy", "physiotherapist"), (r"(?:adult\s+|children'?s\s+)?nursing", "registered nurse"),
    (r"mental\s+health\s+nursing", "mental health nurse"),
    (r"midwifery", "midwife"), (r"pharmacy", "pharmacist"), (r"occupational\s+therapy", "occupational therapist"),
    (r"paramedic\s+science", "paramedic"), (r"radiography", "radiographer"), (r"dietetics", "dietitian"),
    (r"(?:qa|quality\s+assurance|software\s+test(?:ing)?|testing)(?:\s*/\s*software\s+testing)?", "QA tester"),
    (r"waiting(?:\s+(?:staff|tables))?|waitressing", "waiter"), (r"bar(?:\s*tending)?", "bartender"),
    (r"software\s+(?:engineering|development)|coding|programming", "software engineer"),
    (r"(?:front[- ]?end)(?:\s+(?:development|web))?", "frontend developer"),
    (r"(?:back[- ]?end)(?:\s+development)?", "backend developer"), (r"web\s+(?:development|design)", "web developer"),
    (r"data\s+(?:analysis|analytics)|analytics", "data analyst"), (r"data\s+science", "data scientist"),
    (r"data\s+engineering", "data engineer"), (r"machine\s+learning|ai", "machine learning engineer"),
    (r"graphic\s+design|visual\s+communication", "graphic designer"), (r"interior\s+design", "interior designer"),
    (r"(?:ux|ui|ux\s*/\s*ui|ui\s*/\s*ux|user\s+experience|product)\s+design", "UX designer"),
    (r"project\s+management", "project manager"), (r"product\s+management", "product manager"),
    (r"human\s+resources|hr", "HR assistant"), (r"(?:digital\s+)?marketing", "marketing executive"),
    (r"social\s+media", "social media manager"), (r"copywriting", "copywriter"), (r"journalism", "journalist"),
    (r"accounting|accountancy", "accountant"), (r"bookkeeping|book-keeping", "bookkeeper"), (r"payroll", "payroll administrator"),
    (r"retail|(?:a\s+)?shops?", "retail assistant"), (r"warehouses?|warehousing", "warehouse operative"),
    (r"(?:business\s+)?admin(?:istration)?|office", "admin assistant"), (r"it|ict|computing", "IT support technician"), (r"reception", "receptionist"), (r"cleaning", "cleaner"),
    (r"(?:social\s+)?care|caring", "care assistant"), (r"childcare|early\s+years|childhood\s+practice|nursery", "nursery practitioner"),
    (r"teaching", "teacher"), (r"customer\s+(?:service|support|care)", "customer service advisor"), (r"security", "security officer"),
    (r"hospitality|hotels?", "hotel receptionist"), (r"it\s+support|tech(?:nical)?\s+support", "IT support technician"),
    (r"cyber\s*security|information\s+security", "cyber security analyst"), (r"devops", "DevOps engineer"),
    (r"lab(?:oratory)?", "lab technician"), (r"clinical\s+research", "clinical research associate"),
    (r"mechanical(?:\s+engineering)?", "mechanical engineer"), (r"civil(?:\s+engineering)?", "civil engineer"),
    (r"electrical(?:\s+(?:and|&)\s+electronic)?(?:\s+engineering)?", "electrical engineer"), (r"chemical\s+engineering", "chemical engineer"),
    (r"structural(?:\s+engineering)?", "structural engineer"), (r"aerospace(?:\s+engineering)?", "aerospace engineer"),
    (r"law|legal", "legal assistant"), (r"finance", "finance assistant"), (r"welding", "welder"), (r"fitness|personal\s+training", "personal trainer"),
    (r"librar(?:y|ies)|archives", "library assistant"), (r"architecture", "architectural assistant"),
    (r"carpentry|joinery", "carpenter"), (r"plumbing", "plumber"), (r"sales", "sales executive"),
    (r"procurement|purchasing", "procurement manager"), (r"logistics|supply\s+chain", "logistics coordinator"),
    (r"events?(?:\s+management)?", "event coordinator"), (r"fundraising", "fundraiser"),
    (r"video\s+(?:editing|production)", "video editor"), (r"illustration", "illustrator"), (r"photography", "photographer"),
]
_DISC = [(re.compile(rf"(?:{p})", re.I), r) for p, r in _DISCIPLINES]
# A bare 'assistant' / 'supervisor' takes its field from where it was ('Saturday assistant, homeware shop').
_BARE = {"assistant", "supervisor", "manager", "worker", "operative", "associate", "officer", "leader", "representative",
         "coordinator", "executive", "operator", "attendant", "director", "keeper", "technician", "agent", "specialist",
         "consultant", "crew", "handler", "administrator", "partner", "sister"}
_WHERE = [(r"shop|store|retail|supermarket|boutique|outlet|department\s+store", "retail"), (r"warehouse|depot|distribution", "warehouse"),
          (r"kitchen|restaurant|caf[eé]|bistro|catering", "kitchen"), (r"care\s+home|nursing\s+home", "care"),
          (r"school|classroom|academy", "teaching"), (r"nursery", "nursery"), (r"office", "office"), (r"hotel", "hotel"),
          (r"zoo|wildlife|animal|primate|mammal", "zoo")]
# 'First Last' where Last is also a job: a name, unless the word before belongs to that job ('pastry cook').
_SURNAMES = {"cook", "baker", "butcher", "carpenter", "porter", "gardener", "painter", "farmer", "driver", "steward", "tailor",
             "keeper", "leader", "potter", "mason", "clerk", "guard", "ranger", "fellow", "archer", "banker", "builder",
             "joiner", "roofer", "glazier", "tyler", "warden", "singer", "trainer", "page", "barber", "dancer"}
_JOB_QUALIFIERS = {"head", "pastry", "line", "assistant", "school", "kitchen", "night", "van", "delivery", "bus", "lorry", "hgv",
                   "landscape", "security", "team", "park", "investment", "house", "personal", "master", "senior", "junior",
                   "apprentice", "trainee", "hospital", "site", "shift", "artisan", "craft", "bench", "forklift", "taxi", "bread",
                   "commis", "breakfast", "grill", "fire", "traffic", "research", "teaching", "lead", "chief", "youth", "train"}


# 'Bakers & Cooks Ltd', 'J. Butcher & Sons', 'Carpenter Electrical Services': an employer, never a job title
_COMPANY_RE = re.compile(r"\b(?:ltd|limited|llc|inc|plc|gmbh|pty|llp|b\.v)\b\.?|&\s*(?:sons?|co|daughters?)\b|"
                         r"\b(?:services|solutions|holdings|enterprises|brothers|partners)$", re.I)


def _clean(seg: str) -> str:
    seg = re.sub(r"\([^()]{0,200}\)", " ", str(seg or "")[:600])
    seg = re.sub(r"^[^\w£$(+]+", "", seg)
    return " ".join(seg.replace("’", "'").split()).strip(" .:;,*-–—")


def tidy(role: str) -> str:
    out = [w.upper() if w.upper() in _KEEP_CAPS and w.upper() != "DEVOPS" else "DevOps" if w.lower() == "devops" else w.lower()
           for w in role.split()]
    s = " ".join(out)
    return s[:1].upper() + s[1:]


def _school_phase(role: str) -> str:
    """'Key Stage 2 Teacher', 'Year 4 teacher' -> 'primary teacher'; 'KS3 maths teacher' -> 'maths teacher'."""
    if not re.search(r"\bteacher$", role, re.I):
        return role
    r = re.sub(r"\b(?:key\s+stage\s*[12]|ks\s*[12]|years?\s*[1-6]|eyfs|reception(?:\s+class)?|class|primary\s+school|elementary)\b",
               "primary", role, flags=re.I)
    r = re.sub(r"\b(?:key\s+stage\s*[345]|ks\s*[345]|years?\s*(?:7|8|9|1[0-3])|high\s+school|secondary\s+school)\b", "secondary",
               r, flags=re.I)
    ws = list(dict.fromkeys(r.split()))
    if "secondary" in [w.lower() for w in ws] and len(ws) > 2:  # 'secondary maths teacher' -> 'maths teacher'
        ws = [w for w in ws if w.lower() != "secondary"]
    return " ".join(ws)


def title_in(seg: str, line: str = "") -> tuple[str, str | None] | None:
    """The job title in a short piece of text, and its level word: 'Senior Staff Nurse (Band 6)' -> ('Staff nurse',
    'senior'). None when there isn't one. `line` is the full line, for a bare 'assistant'."""
    s = _clean(seg)
    if not s or re.search(r"@|https?:|www\.", s) or _COMPANY_RE.search(s) or re.match(r"^references?\b", s, re.I):
        return None
    m = re.match(r"^(?:now|current(?:ly)?|before(?:\s+(?:joining|that|this))?|previously)\s*:\s*", s, re.I)
    s = s[m.end():] if m else s
    m = re.match(r"^((?:head|director|vp|vice\s+president)\s+of\s+[A-Za-z&]+(?:\s+(?:and|&)\s+[A-Za-z]+)?)\b", s, re.I)
    if m:
        return tidy(m.group(1)), "senior"
    words = re.findall(r"[A-Za-z0-9&+#'./-]+", s)[:14]
    lows = [w.lower().strip(".'") for w in words]

    def noun(w: str) -> bool:
        return w in _NOUNS or (w.endswith("s") and w[:-1] in _NOUNS)

    idx = None
    for i, w in enumerate(lows):
        parts = w.split("/")
        if noun(w) or (len(parts) > 1 and any(noun(p) for p in parts)) or (w in _ABBREV and words[i].isupper() and len(w) >= 2):
            idx = i
            # run on through 'nurse practitioner', 'pharmacist manager'; stop at the first gap
            while idx + 1 < len(lows) and noun(lows[idx + 1]) and lows[idx + 1] not in {"crew"}:
                idx += 1
            break
    if idx is None:  # 'IT apprentice', 'Physiotherapy Graduate': the field names the job, the last word the level
        m = re.match(r"^(?P<f>[A-Za-z&/ -]{2,30}?)\s+(?:apprentice|trainee|graduate|student|intern)\b", s, re.I)
        d = _discipline(m.group("f")) if m else None
        return (tidy(d), "junior") if d else None
    if lows[idx] in _ABBREV and words[idx].isupper():
        level = "senior" if set(lows[:idx]) & _LEVEL_UP else "junior" if set(lows[:idx]) & _LEVEL_DOWN else None
        return tidy(_ABBREV[lows[idx]]), level
    start = idx
    while start > 0 and idx - start < 4 and lows[start - 1] not in _STOP and not re.fullmatch(r"\d{4}", lows[start - 1]):
        start -= 1
    if start > 0 and lows[start - 1] == "and" and start >= 2 and lows[start - 2] not in _STOP and idx - start <= 1:
        start -= 2  # 'health and safety officer', 'sales and marketing manager'
    pick = words[start:idx + 1]
    level = None
    out: list[str] = []
    for w in pick:
        lw = w.lower().strip(".'")
        last = w is pick[-1]
        if not last and lw in _LEVEL_DOWN:
            level = "junior"
            continue
        if not last and lw in _LEVEL_UP and not (lw == "executive" or (lw == "head" and lows[idx] in {"chef", "teacher", "gardener"})
                                                or (lw == "staff" and lows[idx] == "nurse")):
            level = level or "senior"
            continue
        if not out and (lw in _DROP_LEAD or (w.isupper() and len(w) <= 5 and w.upper() not in _KEEP_CAPS and not s.isupper())
                        or re.fullmatch(r"\d+(?:st|nd|rd|th)?", lw)) and not last:
            continue
        if not out and lw == "registered" and not lows[idx].startswith("nurse"):
            continue
        out.append(w)
    if not out:
        return None
    if "/" in out[-1]:  # 'operator/videographer'
        out[-1] = next((p for p in out[-1].split("/") if noun(p.lower())), out[-1].split("/")[0])
    lastw = out[-1].lower()
    if lastw.endswith("s") and lastw[:-1] in _NOUNS:
        out[-1] = out[-1][:-1]
    role = _school_phase(" ".join(out).strip("/&+-. "))
    if re.search(r"\b(?:class\s*(?:1|2|one|two)|c\s*\+\s*e|artic(?:ulated)?|rigid)\b.*\bdriver$", role, re.I):
        role = "HGV driver"
    if role.lower() == "team leader":  # which kind is in the lines around it: '* Open and close the store'
        low = f"{line} {seg}".lower()
        where = next((f for p, f in _WHERE[:6] if re.search(rf"\b(?:{p})s?\b", low)), None)
        role = f"{where} team leader" if where else role
    if role.lower() in _BARE:  # 'assistant' alone says nothing: take the workplace, or give up
        low = f"{line} {seg}".lower()
        where = next((f for p, f in _WHERE if re.search(rf"\b(?:{p})s?\b", low)), None)
        if where == "zoo" and role.lower() == "keeper":
            return "Zookeeper", level
        if not where or where == "zoo":
            return None
        role = {"retail manager": "store manager", "care manager": "care home manager", "kitchen manager": "kitchen manager",
                "care worker": "care assistant", "hotel assistant": "hotel receptionist"}.get(f"{where} {role.lower()}",
                                                                                                f"{where} {role.lower()}")
    if role.lower() in {"apprentice", "student", "graduate", "intern", "fellow", "crew"}:
        return None
    return tidy(role), level


_FIELD_NOUN = {"design": "designer", "engineering": "engineer", "management": "manager", "analysis": "analyst", "maintenance": "maintenance technician"}


def _discipline(phrase: str) -> str | None:
    p = " ".join(re.sub(r"[^\w\s/&'-]", " ", phrase.lower()).split())
    p = re.sub(r"^(?:(?:an?|the|my|some|any|entry|level|entry-level|junior|graduate|trainee|full|part|time|part-time|full-time|first|new|paid|"
               r"summer|studio)\s+)+", "", p)
    p = re.sub(r"\s+(?:roles?|positions?|jobs?|work|posts?|internships?|placements?|career|graduate|opportunit\w+|industry|sector)\b.*$", "", p)
    known = next((r for rx, r in _DISC if p and rx.fullmatch(p)), None)
    if known or not p:
        return known
    m = re.fullmatch(r"((?:[a-z]{4,}\s+){1,2})(design|engineering|management|analysis)", p)  # 'instructional design'
    return f"{m.group(1).strip()} {_FIELD_NOUN[m.group(2)]}" if m and not set(m.group(1).split()) & (_STOP | _DROP_LEAD) else None


# ------------------------------------------------------------------------------------------------ the layout
_SECTION_RE = re.compile(
    r"^(?:my\s+)?(?:(?:professional|personal|career|executive|relevant|key|core|work|clinical|research|teaching|academic|employment|"
    r"additional|technical|selected|other|recent|previous|current|voluntary)\s+)*"
    r"(?:experience|employment(?:\s+history)?|work(?:\s+history)?|history|career(?:\s+(?:history|to\s+date|summary|objective))?|"
    r"education(?:\s*(?:&|and)\s*\w+)?|degrees?|studies|qualifications?|training|skills?(?:\s*(?:&|and)\s*\w+)?|competenc(?:y|ies|e)|capabilities|"
    r"profile|summary|statement|objective|about(?:\s+me)?|interests?|hobbies|references?|certifications?(?:\s*(?:&|and)\s*\w+)?|"
    r"where|positions\s+held|licen[cs]es?(?:\s*(?:&|and|/)\s*\w+)*|licensure(?:\s*(?:&|and)\s*\w+)?|projects?|languages?|achievements|highlights|publications|"
    r"volunteering|appointments|positions|posts?|placements?|registration|credits|awards|strengths|tools|software|stack|other|also|"
    r"where\s+i(?:'ve|\s+have)?\s+\w+(?:\s+\w+)?|what\s+i\s+\w+(?:\s+\w+)?|what\s+i've\s+done|self[- ]taught.*)\s*:?\s*$", re.I)
_WORK_SECTION_RE = re.compile(r"experience|employment|work\b|history|career\s+(?:to|hist)|positions|posts?\b|appointments|placements?|credits|"
                              r"where\b|^career$|current|jobs?\b|what\s+i'?ve?\s+(?:have\s+)?done|clients", re.I)
_NOT_WORK_SECTION_RE = re.compile(r"education|degree|studies|qualif|training|skills?|competenc|capabilit|interests?|hobbies|references|certific|licen|language|"
                                  r"publications|awards|volunteer|software|stack|tools|profile|summary|objective|statement|about|projects?|other|also", re.I)
_SKIP_LINE_RE = re.compile(r"^(?:curriculum\s+vitae|c\.?v\.?|r[eé]sum[eé]|page\s+\d+(?:\s+of\s+\d+)?|[-=_*•·\s]+|\d{1,2}|confidential|contact(?:\s+info)?|"
                           r"\d+\+?\s+connections|\(?(?:she|he|they)\s*/\s*(?:her|him|them|they)(?:\s*/\s*\w+)?\)?(?:\s*[·|•].*)?|…?\s*see\s+more|show\s+all.*)$", re.I)
_MESSAGE_RE = re.compile(r"^(?:(?:hi|hey|hello|hiya)\b.*\b(?:cv|resume|job|work|me)\b|(?:here(?:'s|\s+is)|this\s+is)\s+my\s+(?:cv|resume)|"
                         r"(?:my\s+)?(?:cv|resume)\s*:?$|(?:can|could)\s+you\s+.*\b(?:cv|job|work)\b)", re.I)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.[\w.]{1,63}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,5}\)?[\s.-]?){2,4}\d{3,4}(?!\d)")
_URL_RE = re.compile(r"\b(?:https?://|www\.)?[\w-]+\.(?:com|org|net|io|co\.uk|dev|me)(?:/\S*)?", re.I)
_SPLIT_RE = re.compile(r"\s*(?:[|•·,;\t→»~]|\s[-–—]+\s|(?<=\w)[–—](?=\s)|\s//\s|\s/\s|@\s|\s{2,}|\s\.\s|(?<=\w)\s+at\s+(?=[A-Z]))\s*")
_NOW = r"present|now|current(?:ly)?|today|to\s+date|date|ongoing|onwards"
# never inside a word: 'Oakridge Primary — Sept 2024' has no March in it
_MONTH = r"(?<![a-z])(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?|spring|summer|autumn|fall|winter|early|late|mid|0?[1-9]/|1[0-2]/)"
_RANGE_RE = re.compile(
    rf"(?:(?P<m1>{_MONTH})[\s-]*)?(?P<y1>(?:19|20)\d\d|'\d\d)\s*(?:-|–|—|to|until|till|/|\s{{1,3}})\s*"
    rf"(?:(?:(?P<m2>{_MONTH})[\s-]*)?(?P<y2>(?:19|20)\d\d|'?\d\d(?!\d))|(?P<now>{_NOW}))\b"
    rf"|(?:since|from)\s+(?:(?P<m3>{_MONTH})\s*)?(?P<y3>(?:19|20)\d\d)\b"
    rf"|(?:(?P<m4>{_MONTH})\s*)?(?P<y4>(?:19|20)\d\d)\s+(?:onwards|to\s+date|on(?=\s*(?:$|[).,;])))"
    rf"|(?P<m5>{_MONTH})\s*(?:-|–|—|to)\s*(?P<m6>{_MONTH})\s*(?P<y5>(?:19|20)\d\d)", re.I)
_PRESENT_RE = re.compile(rf"\b(?:{_NOW}|since)\b|\b(?:19|20)\d\d\s+on\s*$", re.I)
_SHORT_DATES_RE = re.compile(rf"(?<![\d/])(0?[1-9]|1[0-2])/(\d\d)\s*[-–—]\s*(?:(0?[1-9]|1[0-2])/(\d\d)(?![\d/])|(?={_NOW}))", re.I)


def _full_dates(text: str) -> str:
    """'11/23 – date' -> '11/2023 – date', '02/22 – 10/23' -> '02/2022 – 10/2023'."""
    def full(m: re.Match) -> str:
        yy = lambda y: ("19" if int(y) > 60 else "20") + y  # noqa: E731
        return f"{m.group(1)}/{yy(m.group(2))} - " + (f"{m.group(3)}/{yy(m.group(4))}" if m.group(3) else "")
    return _SHORT_DATES_RE.sub(full, text)


def _lines(text: str) -> list[str]:
    raw = [ln.strip() for ln in str(text or "")[:MAX_CHARS].replace("\r", "\n").split("\n")]
    return [ln for ln in raw if ln]


def _is_section(line: str) -> bool:
    return len(line) <= 48 and bool(_SECTION_RE.match(_clean(line)))


_ADVERT_RE = re.compile(r"\b(?:email|send|submit)\s+(?:us\s+)?(?:your|a)\s+(?:cv|resume|application)|\bclosing\s+date|\bhow\s+to\s+apply|\bapply\s+(?:now|by|today)|"
                        r"\b(?:full\s+)?training\s+(?:is\s+)?(?:given|provided)|^benefits\s*:?\s*$|\bat\s+least\s+\d+\s+years?|\bwe\s+(?:offer|are\s+looking|need)|"
                        r"\b(?:the\s+)?(?:ideal|successful)\s+candidate|\bmeals\s+on\s+duty|\binterviews?\s+(?:will|on|from|\d)", re.I | re.M)


def is_advert(text: str) -> bool:
    """A job advert laid out like a CV: two or more things only an employer writes, and nobody saying 'I'."""
    t = str(text or "")[:MAX_CHARS]
    top = "\n".join(_lines(t)[:5])
    if _RANGE_RE.search(t) and (_EMAIL_RE.search(top) or any(len(re.sub(r"\D", "", m.group(0))) >= 10 for m in _PHONE_RE.finditer(top))):
        return False  # a person's contact details on top and dated jobs: a CV, even one about training or interviews
    return len({m.group(0).lower() for m in _ADVERT_RE.finditer(t)}) >= 2 and len(re.findall(r"\b(?:I|my|I've|I'm)\b", t)) <= 1


def says_cv(text: str) -> bool:
    """It names itself a CV and carries a person's contact details: never mistaken for a job advert."""
    top = _lines(str(text or "")[:3000])
    return bool(_EMAIL_RE.search("\n".join(top[:12]))) and any(
        re.match(r"^(?:curriculum\s+vitae|c\.?v\.?|r[eé]sum[eé])\b", ln, re.I) or re.match(r"^(?:full\s+)?name\s*[:\t]", ln, re.I) for ln in top[:4])


def is_cv(text: str) -> bool:
    """A CV, however it was pasted: contact details, CV headings, job dates, several lines. Never a job advert."""
    t = str(text or "")[:MAX_CHARS]
    if len(t) < 90:
        return False
    lines = _lines(t)
    score = 0
    if _EMAIL_RE.search(t[:3000]):
        score += 2
    elif _PHONE_RE.search(re.sub(r"(?:19|20)\d\d\s*[-–]\s*(?:19|20)?\d\d", " ", t[:3000])):
        score += 1
    if any(_SKIP_LINE_RE.match(ln) and re.search(r"cv|vitae|sum", ln, re.I) or _MESSAGE_RE.match(ln) and re.search(r"\bcv\b|resume", ln, re.I)
           for ln in lines[:3]):
        score += 2
    score += min(3, sum(1 for ln in lines if _is_section(ln)))
    score += 2 if re.search(r"^[ \t]*\d{1,6}\+?[ \t]+connections[ \t]*$|·[ \t]*Contact[ \t]+info[ \t]*$", t, re.I | re.M) else 0  # a LinkedIn profile
    score += min(2, len(_RANGE_RE.findall(t)))
    score += 1 if len(lines) >= 5 else 0
    if score <= 2 and not _EMAIL_RE.search(t[:3000]):
        return False  # a message with a phone number and a sign-off, no heading and no dates
    score += 1 if len(re.findall(r"\b(?:19|20)\d\d\b", t)) >= 3 and not _RANGE_RE.search(t) else 0
    score += 1 if re.search(r"\b(?:gcses?|a[- ]levels?|b\.?sc|b\.?a|m\.?sc|nvq|btec|diploma|left\s+school|finished\s+(?:school|college|uni\w*))\b", t, re.I) else 0
    score += 1 if re.search(r"\b(?:looking\s+for|seeking|i\s+want|i'd\s+like)\b[^.\n]{0,40}\b(?:jobs?|roles?|work|posts?|positions?)\b", t, re.I) else 0
    if re.search(r"\b(?:we\s+are\s+looking|we're\s+looking|you\s+will\b|you'll\b|join\s+our|apply\s+now|how\s+to\s+apply|about\s+the\s+role|"
                 r"the\s+ideal\s+candidate|what\s+we\s+offer|job\s+description)", t, re.I) \
            and len(re.findall(r"\b(?:I|my|I've|I'm)\b", t)) <= 3:
        score -= 4
    return score >= 4


# ------------------------------------------------------------------------------------------------ the job
_TARGET_LABEL_RE = re.compile(
    r"^(?:looking\s+for|target(?:\s+(?:role|job|position))?|(?:career\s+)?objective|desired\s+(?:role|job|position)|"
    r"(?:role|position|job)\s+(?:sought|wanted|desired)|seeking|applying\s+for|open\s+to)\s*[:\-–]\s*(?P<x>.+)$", re.I)
_TARGET_HEAD_RE = re.compile(r"^(?:target(?:\s+(?:role|job|position))?|(?:career\s+)?objective|desired\s+(?:role|job|position)|looking\s+for|"
                             r"(?:role|position)\s+(?:sought|wanted))\s*:?$", re.I)
_TARGET_CUE_RE = re.compile(
    r"\b(?:(?P<change>mov(?:e|ing)\s+(?:across\s+)?in\s*to|retrain(?:ed|ing)?\s+(?:as|in)|transition(?:ing)?\s+(?:in)?to|switch(?:ing)?\s+(?:in)?to|"
    r"(?:a\s+)?move\s+into|chang(?:e|ing)\s+(?:career\s+)?(?:in)?to|career\s+change\s+(?:in)?to|break(?:ing)?\s+into|get(?:ting)?\s+into)|"
    r"(?:i\s+am\s+|i'm\s+|im\s+|now\s+|currently\s+)?(?:looking|searching|applying|hoping)\s+(?:for|to\s+(?:step\s+up\s+to|become|work\s+as|join\s+as|find))|"
    r"(?:am\s+)?looking(?=\s+an?\s)|seeking|(?:to\s+)?(?:secure|obtain|gain|find)\s+(?:an?\s+)?(?:\w+\s+)?(?:role|position|job|post)?\s*(?:as|in)?|"
    r"(?:want|need|after)\s+(?:any|an?|some)\s+(?:[\w-]+\s+)?(?:job|work|role|position)\s+(?:in|as|with)|"
    r"(?:want|wanted|hope|aim|like|love)\s+to\s+(?:be|become|work\s+(?:as|in)|get\s+(?:a\s+job|work)\s+(?:as|in)))\s+"
    r"(?P<x>[^.;:\n!?()]{2,90})", re.I)
_SUMMARY_RE = re.compile(
    r"(?:^|[.!?]\s+|\bi\s*(?:'?a?m|'ve\s+been|\s+am|\s+have\s+been|\s+was)\s+(?:currently\s+|now\s+)?(?:working\s+as\s+|employed\s+as\s+)?(?:an?\s+)?)"
    r"(?P<x>[^.;:\n!?]{3,80})", re.I)


_FAMILIES = [{"care", "carer", "healthcare", "support"}, {"chef", "cook", "sous", "kitchen", "commis"},
             {"admin", "administrative", "administrator", "office", "receptionist", "secretary"},
             {"developer", "engineer", "programmer", "software", "devops"}, {"retail", "sales", "store", "shop"},
             {"designer", "illustrator", "art"}, {"driver", "courier"}, {"lecturer", "professor", "tutor"},
             {"accountant", "bookkeeper", "finance", "financial", "accounts", "payroll", "payable", "ledger"}, {"carpenter", "joiner"}, {"welder", "fabricator"},
             {"videographer", "camera", "video"}, {"scientist", "researcher", "postdoc"}, {"nurse", "sister", "matron", "nursing"}]
_GENERIC_ROLE = {"team", "leader", "supervisor", "manager", "assistant", "senior", "junior", "deputy"}


def _same_field(a: str, b: str) -> bool:
    """The same line of work, for counting years: 'Care assistant' then 'Healthcare assistant'."""
    wa, wb = (set(re.findall(r"[a-z]+", x.lower())) for x in (a, b))
    for w in (wa, wb):  # a 'payroll administrator' is a finance job, no kin to a receptionist
        if "administrator" in w and w - {"administrator", "admin", "office", "senior", "junior", "assistant"}:
            w.discard("administrator")
    return _same(a, b) or any(wa & f and wb & f for f in _FAMILIES)


def _same(a: str, b: str) -> bool:
    drop = {"assistant", "manager", "officer", "worker", "senior", "junior", "lead", "of", "and", "the"}
    wa, wb = ({w for w in re.findall(r"[a-z]+", x.lower())} for x in (a, b))
    return bool((wa - drop) & (wb - drop)) or wa == wb


def _phrase_title(phrase: str) -> tuple[str, str | None, bool] | None:
    """(title, level, exact) from the words after 'looking for': a named title, else the job in a named field."""
    level = "junior" if re.search(r"\b(?:entry[- ]level|junior|graduate|trainee|intern(?:ship)?|apprentice(?:ship)?|first\s+job|placement)\b",
                                  phrase, re.I) else None
    phrase = re.sub(r"^\s*(?:an?\s+|my\s+)?(?:career\s+)?(?:move|change|switch|transition)\s+(?:in\s*)?to\s+", "", phrase, flags=re.I)
    phrase = re.sub(r"^(?:for\s+)?(?:an?\s+|my\s+|new\s+|any\s+|some\s+|the\s+|civilian\s+|permanent\s+|full[- ]time\s+|part[- ]time\s+)*(?:(?:job|role|position|work|post|career|opportunity|something|anything)\s+"
                    r"(?:as|in|within|with)\s+)?(?:an?\s+)?", "", phrase.strip(), flags=re.I)
    for part in re.split(r"\s+(?:or|and)\s+|\s*[,/]\s*", phrase)[:2]:
        part = re.split(r"\s+(?:where|which|that|who|with|within|at|for|around|near|because|so|in\s+(?:a|an|the|my|and|[A-Z]))\b", part, maxsplit=1)[0]
        t = title_in(" ".join(part.split()[:6]), phrase)
        if t and not re.search(r"\b(?:bring|manage|lead|help|support|train|mentor)\b", part, re.I):
            return t[0], t[1] or level, True
        d = _discipline(part)
        if d:
            return tidy(d), level, False
    d = _discipline(re.split(r"\s+(?:where|which|that|with|at|in)\s+", phrase, maxsplit=1)[0])
    return (tidy(d), level, False) if d else None


def _name_line(lines: list[str]) -> int | None:
    """Which line holds the person's name: the first real line (or 'Name: ...'), as long as it reads like a name."""
    for i, ln in enumerate(lines[:14]):
        if re.match(r"^(?:full\s+)?name\s*[:\t]|^my\s+name\s+is\b", ln, re.I):
            return i
    for i, ln in enumerate(lines[:8]):
        if _SKIP_LINE_RE.match(ln) or _MESSAGE_RE.match(ln) or _is_section(ln):
            continue
        first = _clean(_SPLIT_RE.split(re.sub(r"^curriculum\s+vitae\s*", "", ln, flags=re.I))[0])
        ws = re.findall(r"[^\W\d_][\w.'’-]*", first)
        if not 1 < len(ws) <= 5 or _EMAIL_RE.search(first) or re.search(r"\d", first):
            if i == 0 and len(lines) > 1:
                continue
            continue
        last = ws[-1].lower()
        if (last in _NOUNS or title_in(first)) and not (last in _SURNAMES and ws[-2].lower() not in _JOB_QUALIFIERS):
            return None if i == 0 else None  # the first line is a job title: this CV has no name line
        return i
    return None


def _header_end(lines: list[str]) -> int:
    """The header stops at the first work, education or skills heading, or at the first line with job dates."""
    for i, ln in enumerate(lines):
        if i >= 16:
            return i
        if i >= 1 and ((_is_section(ln) and not re.search(r"profile|summary|statement|objective|about", ln, re.I)) or _RANGE_RE.search(ln)):
            return i
    return len(lines)


def _jobs(lines: list[str], skip: int | None, anywhere: bool = False) -> list[dict[str, Any]]:
    """Work history in order: [{title, level, now, line, near}]. A title counts on a line with dates, or next to one."""
    area = None  # None = no heading seen yet
    marks: list[tuple[int, str | None]] = []
    for i, ln in enumerate(lines):
        if _is_section(ln):
            c = _clean(ln)
            area = "work" if _WORK_SECTION_RE.search(c) and not re.match(r"^(?:key\s+)?skills", c, re.I) else "other"
            if area == "work" and _NOT_WORK_SECTION_RE.search(c) and not re.search(r"experience|employment|history|work", c, re.I):
                area = "other"
            marks.append((i, "head"))
        else:
            marks.append((i, area))
    dated = [bool(_RANGE_RE.search(ln)) or bool(re.search(r"\b(?:19|20)\d\d\b", ln) and len(ln) < 60) for ln in lines]
    out: list[dict[str, Any]] = []
    for i, where in marks:
        if where == "head" or (where == "other" and not anywhere) or i == skip:
            continue
        ln = lines[i]
        near = " ".join(lines[max(0, i - 1):i + 3])
        if not (dated[i] or (i + 1 < len(lines) and dated[i + 1] and not _is_section(lines[i + 1]))
                or (i and dated[i - 1] and marks[i - 1][1] != "head") or (i and marks[i - 1][1] == "head" and where == "work") or (i + 2 < len(lines) and dated[i + 2] and len(ln) < 60)):
            if not re.match(r"^(?:now|current(?:ly)?(?:\s+role)?|before)\s*:", ln, re.I):
                continue
        if re.search(r"\b(?:bsc|ba|msc|ma|phd|llb|gcses?|a[- ]levels?|degree|diploma|university\s+of|modules?|b\.?tech|nvq|hnc)\b", ln, re.I) \
                and not re.search(rf"\b(?:{_NOW})\b", ln, re.I):
            continue
        bullet = bool(re.match(r"^\s*[•\-*–·▪»]\s*", ln)) and not _RANGE_RE.search(ln)
        if bullet:
            continue
        body = _RANGE_RE.sub(" | ", re.sub(r"^(?:now|before(?:\s+(?:joining|that|this))?|current(?:ly)?(?:\s+role)?|from)\s*:\s*", "", ln, flags=re.I))
        body = re.sub(rf"\b(?:{_MONTH.replace('0?[1-9]/|1[0-2]/', 'zzz')})\s*(?=\|)", " ", body, flags=re.I)
        for seg in _SPLIT_RE.split(body):
            if len(seg.split()) > 9:
                seg = " ".join(seg.split()[:9])
            t = title_in(seg, near)
            if t:
                own = _PRESENT_RE.search(ln)
                nxt = i + 1 < len(lines) and dated[i + 1] and not dated[i] and _PRESENT_RE.search(lines[i + 1])
                prev = i and dated[i - 1] and not dated[i] and _PRESENT_RE.search(lines[i - 1])
                nx2 = i + 2 < len(lines) and dated[i + 2] and not dated[i] and not dated[i + 1] and _PRESENT_RE.search(lines[i + 2])
                past = bool(re.match(r"^(?:before|previous(?:ly)?|formerly)\b", ln, re.I))
                out.append({"title": t[0], "level": t[1], "now": bool(own or nxt or prev or nx2) and not past, "past": past, "i": i})
                break
    return out


def _years_between(lines: list[str], jobs: list[dict[str, Any]], role: str, today: dt.date) -> float | None:
    """Years in this line of work, from the dates of the jobs that carry a matching title. None when unclear."""
    months: set[int] = set()
    end_now = today.year * 12 + today.month
    generic = not set(re.findall(r"[a-z]+", role.lower())) - _GENERIC_ROLE or role.lower() == "retail team leader"
    mine = [j for j in jobs if _same_field(j["title"], role) or generic]  # a team leader rose from the same work
    if any(j["level"] != "junior" for j in mine):  # an internship or apprenticeship isn't a year in the job
        mine = [j for j in mine if j["level"] != "junior"]
    first = jobs[0]["i"] if jobs else 0
    above = bool(first and _RANGE_RE.search(lines[first - 1]) and not _RANGE_RE.search(lines[first]))
    for j in mine:
        for k in (j["i"], j["i"] - 1, j["i"] + 1) if above else (j["i"], j["i"] + 1, j["i"] + 2, j["i"] - 1):
            m = _RANGE_RE.search(lines[k]) if 0 <= k < len(lines) else None
            if not m or (k != j["i"] and any(o["i"] == k for o in jobs)):
                continue
            g = m.groupdict()
            y1 = g["y1"] or g["y3"] or g["y4"] or g["y5"]
            y2 = g["y2"] or (g["y5"] if g["y5"] else None)
            y1, y2 = y1.strip("'"), (y2 or "").strip("'") or None
            y1 = "20" + y1 if len(y1) == 2 else y1
            if y2 and len(y2) == 2:
                y2 = y1[:2] + y2
            start = int(y1) * 12 + _month(g["m1"] or g["m3"] or g["m4"] or g["m5"], 6 if not g["m1"] else 1)
            end = end_now if not y2 else int(y2) * 12 + _month(g["m2"] or g["m6"], 6)
            if start <= end <= end_now + 1 and end - start < 600:
                months |= set(range(start, max(end, start + 1)))
            break
    return round(len(months) / 12, 1) if months else None


def _month(word: str | None, default: int) -> int:
    w = str(word or "").lower().strip("./ ")
    names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    if w[:3] in names:
        return names.index(w[:3]) + 1
    if w.isdigit():
        return min(12, max(1, int(w)))
    return {"spring": 4, "summer": 7, "autumn": 10, "fall": 10, "winter": 12, "early": 2, "late": 11, "mid": 6}.get(w, default)


_NUM = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                  "seventeen eighteen nineteen twenty".split())} | {"thirty": 30, "forty": 40, "twenty-five": 25}
_SAID_YEARS_RE = re.compile(rf"\b(?P<n>\d{{1,2}}|{'|'.join(sorted(_NUM, key=len, reverse=True))})\s*\+?\s*(?:and\s+a\s+half\s+)?"
                            r"(?:years?|yrs?)\b(?!\s*(?:old|\d|room|career\s+break|break|group|olds))", re.I)


def _said_years(text: str, role: str = "") -> int | None:
    """'6 years in practice', 'over eleven years': the first one that is about this work, never an age, a break or
    another job ('8 yrs as a delivery driver' for a tram driver)."""
    for m in _SAID_YEARS_RE.finditer(text[:6000]):
        before = text[max(0, m.start() - 28):m.start()].lower()
        after = text[m.end():m.end() + 40].lower()
        if re.search(r"(?:break|aged?|gap|off|out\s+of\s+work|every|next|within|last\s+used|in\s+(?:the\s+)?(?:last|past)|than|final)\s*(?:of\s+|for\s+)?$", before) \
                or re.match(r"\s*(?:career\s+)?(?:break|gap|warranty|contract|degree|course|programme|plan)", after):
            continue
        place = re.search(r"\b(?:worked|work|job|been)\s+(?:in|at)\s+(?:an?\s+|the\s+)?([\w' -]{3,30}?)\s+for\s*$", text[max(0, m.start() - 60):m.start()], re.I)
        kind = next((f for p, f in _WHERE if place and re.search(rf"\b(?:{p})s?\b", place.group(1), re.I)), None)
        if kind and role and not _same_field(f"{kind} assistant", role) and kind not in role.lower():
            continue  # 'worked in a phone shop for three years' says nothing about web development
        other = re.match(r"\s*(?:'\s*)?(?:of\s+|experience\s+)*(?:as|in|teaching|working\s+(?:as|in))\s+(?:an?\s+)?([^.,;\n]{3,40})", text[m.end():m.end() + 60], re.I)
        if other and role:
            t = title_in(other.group(1), other.group(1)) or ((_discipline(other.group(1)) or "", None) if _discipline(other.group(1)) else None)
            if t and not _same_field(t[0], role):
                continue
            if re.search(r"\b(?:type\s+)?jobs?\b", other.group(1), re.I) and not _same_field(other.group(1), role):
                continue
        n = m.group("n").lower()
        v = int(n) if n.isdigit() else _NUM[n]
        if 0 < v <= 50:
            return v
    return None


def _level_for(years: float | None) -> str | None:
    if years is None:
        return None
    return "junior" if years < 2 else "mid" if years < 5 else "senior"


def _summary(flat: str, name: str) -> tuple[str, str | None] | None:
    """What the CV calls the person: 'I am a midwife who...', 'Support worker with 3 years experience'."""
    m = re.search(r"\byears?\s+(?:of\s+experience\s+)?as\s+(?:an?\s+)(?P<x>[^.,;:\n!?()]{3,60})", flat[:2500], re.I)  # 'after 7 years as a ...'
    if m and len(m.group("x").split()) <= 7:
        t = title_in(re.split(r"\s+(?:with|who|at|for|in|and)\b", m.group("x"), maxsplit=1)[0], m.group("x"))
        if t:
            return t
    for m in _SUMMARY_RE.finditer(flat[:2500]):
        x = m.group("x").strip()
        if name and x.startswith(_clean(name)[:12]):
            x = x[len(_clean(name)):]
        x = re.split(r"\s+(?:with|who|at|for|in|based|looking|since|returning|and|by|has)\b|,", x, maxsplit=1)[0]
        t = title_in(x, x) if len(x.split()) <= 7 else None
        if t:
            return t
    return None


def _find_role(text: str, lines: list[str]) -> dict[str, Any]:
    name_i = _name_line(lines)
    jobs = _jobs(lines, name_i) or _jobs(lines, name_i, anywhere=True)
    recent = next((j for j in jobs if j["now"]), next((j for j in jobs if not j["past"]), None))
    found: dict[str, Any] = {"jobs": jobs, "recent": recent, "name_i": name_i}

    flat = " ".join(lines)
    summary = _summary(flat, lines[name_i] if name_i is not None else "")

    def got(title: str, level: str | None, how: str, change: bool = False) -> dict[str, Any]:
        if how == "target" and " " not in title:
            # 'my first developer role', 'a permanent technician job': which kind is said elsewhere in the CV
            fuller = [t for t in ([summary[0]] if summary else []) + [j["title"] for j in jobs] if t.lower().split()[-1] == title.lower()]
            title = fuller[0] if fuller else title
        return {**found, "role": title, "level": level, "how": how, "change": change}

    # 1. the job they say they want
    weak = None
    for i, ln in enumerate(lines):
        m = _TARGET_LABEL_RE.match(ln)
        x = m.group("x") if m else lines[i + 1] if _TARGET_HEAD_RE.match(_clean(ln)) and i + 1 < len(lines) else None
        if x is None:
            continue
        for sent in re.split(r"(?<=[.!?])\s+", x)[:2]:
            m2 = _TARGET_CUE_RE.search(sent)
            t = _phrase_title(m2.group("x")) if m2 else None
            t = t or (_phrase_title(sent) if m or len(sent.split()) <= 12 else None)
            if t:
                return got(t[0], t[1], "target")
    for m in _TARGET_CUE_RE.finditer(flat):
        t = _phrase_title(m.group("x"))
        if not t:
            continue
        if t[2] or m.group("change") or re.match(r"\s*(?:an?\s+)?(?:career\s+)?(?:move|change|switch|transition)\s+(?:in\s*)?to\b", m.group("x"), re.I):
            return got(t[0], t[1], "target", bool(m.group("change") or re.search(r"\b(?:move|change|switch|transition)\s+(?:in\s*)?to\b", m.group(0), re.I)))
        weak = weak or t

    # 2. a job title at the top, never the name
    end = _header_end(lines)
    for i, ln in enumerate(lines[:end]):
        if _SKIP_LINE_RE.match(ln) or _MESSAGE_RE.match(ln) or _is_section(ln):
            continue
        if re.match(r"^(?:before|previously|formerly|address|email|e-mail|mobile|tel|phone|gmc|nmc|nmbi|hcpc|gphc|portfolio|home|location|visa)\b", ln, re.I):
            continue
        segs = [s for s in _SPLIT_RE.split(re.sub(r"^(?:job\s+title|title|occupation|profession)\s*[:\t]\s*", "", ln, flags=re.I)) if s]
        if i == name_i:
            segs = segs[1:]
        if len(ln.split()) > 14 or re.search(r"[.!?]\s+\w", ln):  # a sentence: that's the summary, read below
            first = re.split(r"[.!?]\s+", ln, maxsplit=1)[0]
            t = title_in(first, first) if len(first.split()) <= 4 and i != name_i else None
            if t and _clean(first).lower().endswith(t[0].lower().split()[-1]):  # 'Electrician. 15 yrs, time served.'
                return got(t[0], t[1], "title")
            continue
        for seg in segs:
            if len(seg.split()) <= 7 and not re.match(r"^(?:i|i'm|im|i've|my)\b", seg, re.I):
                t = title_in(seg, ln)
                if t:
                    return got(t[0], t[1], "title")

    # 3. the current or latest job, 4. what the summary calls them
    if recent:
        return got(recent["title"], recent["level"], "job")
    if summary:
        return got(summary[0], summary[1], "summary")
    if weak:
        return got(weak[0], weak[1], "target")
    if jobs:
        return got(jobs[0]["title"], jobs[0]["level"], "job")
    for ln in lines[:12]:  # 'Physiotherapy Graduate', 'graphic design / art direction'
        for seg in _SPLIT_RE.split(ln):
            d = _discipline(re.sub(r"\b(?:student|graduate|b\.?sc|ba|b\.?eng|m\.?eng|m\.?sc|ma|llb|degree|hons)\b", " ", _clean(seg), flags=re.I))
            if d and len(seg.split()) <= 5 and not _is_section(ln):
                return got(tidy(d), "junior" if re.search(r"graduate|student", ln, re.I) else None, "title")
    return {**found, "role": None, "level": None, "how": None, "change": False}


# ------------------------------------------------------------------------------------------------ the town
_POSTCODES = [("CA", re.compile(r"\b[A-Z]\d[A-Z]\s?\d[A-Z]\d\b")), ("GB", re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?(?:\s*\d[A-Z]{2})?\b")),
              ("IE", re.compile(r"\b[A-Z]\d[\dW]\s?[A-Z0-9]{4}\b")), ("US", re.compile(r"\b\d{5}(?:-\d{4})?\b")),
              ("AU", re.compile(r"\b(?:QLD|NSW|VIC|TAS|ACT|NT|SA|WA)\s*\d{4}\b|\b(?:QLD|NSW|VIC|TAS|ACT)\b"))]
_CITY_STATES = {"singapore", "hong kong", "luxembourg", "monaco"}
_COUNTRY_OF = {"GB": "United Kingdom", "CA": "Canada", "IE": "Ireland", "US": "United States", "AU": "Australia"}
_LIVES_RE = re.compile(r"\b(?i:based|living|live|lives|located|resident|residing|home\s+is|stay|staying)\s+(?:in|near|at)\s+(?P<x>[A-Z][^.;|\n()]{2,50})")
_I_LIVE_RE = re.compile(r"\b(?i:i\s+(?:currently\s+|now\s+)?live|i(?:'m|\s+am)\s+(?:currently\s+|now\s+)?(?:living|based))\s+(?i:in|near)\s+(?P<x>[A-Z][\w'-]+(?:[ \t]+[A-Z][\w'-]+){0,2})")
_MOVE_RE = re.compile(r"\b(?i:relocat(?:e|ing)|mov(?:e|ing))\s+(?:back\s+)?to\s+(?P<x>[A-Z][^.;|\n()]{2,50})")
_WANTS_IN_RE = re.compile(r"\b(?i:looking|searching|seeking|want|need)\b[^.;\n]{0,40}\b(?i:work|jobs?|roles?|positions?|posts?)\s+(?:in|near|around)\s+(?P<x>[A-Z][\w'-]+(?:[ \t]+[A-Z][\w'-]+){0,2})")
_BYE_RE = re.compile(r"^(?:many\s+thanks|thanks|thank\s+you|thx|cheers|(?:kind|best|warm)?\s*regards|best(?:\s+wishes)?|yours\s+\w+)\b[^.]{0,20}$", re.I)
_ADDR_LABEL_RE = re.compile(r"^(?:home(?:\s+address)?|address|location|town|city|based|lives?)\s*[:\t]\s*(?P<x>.+)$", re.I)


def _hint(text: str) -> str | None:
    """The country a postcode or phone number gives away (GB, US, CA, IE, AU)."""
    top = text[:900]
    for code in ("CA", "AU"):
        if dict(_POSTCODES)[code].search(top):
            return code
    if re.search(r"(?<!\d)(?:\+44|0)7\d{3}\s?\d{3}\s?\d{3}|\b0(?:20|1\d\d)\s?\d{3,4}\s?\d{4}\b", top) or re.search(
            r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", top):
        return "GB"
    if re.search(r"\b[A-Z]{2}\s+\d{5}\b", top):
        return "US"
    return None


def _town(piece: str, resolve: Callable[[str], dict | None], hint: str | None) -> dict | None:
    """{'city','country'} from an address-like piece: '14 Hawthorn Terrace, Sunderland SR4 7TQ', 'Toledo, OH 43615'."""
    import geo

    s = re.sub(r"^\s*(?:i\s+|i'm\s+)?(?:currently\s+|now\s+)?(?:based|living|live|located)?\s*(?:in|near)\s+", "", piece, flags=re.I)
    s = re.sub(r"\([^)]*\)|\bcity\b(?!\s+of)", " ", s)
    s = re.sub(r"\b(?:in|from|during)\s+(?:early|late|spring|summer|autumn|winter|\w+)\s+20\d\d.*$|\s+(?:in|from|until|since|after)\s+.*$", " ", s)
    for _c, rx in _POSTCODES:
        s = rx.sub(" ", s)
    s = re.sub(r"(?<=[a-z])\s+(?=(?:WA|NSW|QLD|VIC|TAS|ACT|NT|SA|ON|BC|AB|QC|NS|MB|SK|[A-Z]{2})\s*$)", ", ", s.strip())  # 'Perth WA'
    parts = [p.strip(" .-–—") for p in re.split(r"[,|•·;/]|\s[-–—]\s|\s{2,}", s) if p.strip(" .-–—")]
    qual, region = None, None
    for k in range(len(parts) - 1, -1, -1):
        p = parts[k]
        if not re.fullmatch(r"[^\W\d_][^\d@]{1,40}", p) or len(p.split()) > 4:
            continue
        look = p.title() if p.isupper() and len(p) > 3 or p.islower() else p
        info = geo.parse_place(look)
        kind = info.get("kind")
        if info.get("corrected"):
            continue
        if kind == "country" or (kind in ("admin1", "admin2") and k > 0) or re.fullmatch(r"[A-Z]{2,3}", p):
            if kind in ("country", "admin1", "admin2"):  # 'Falmouth, Cornwall', 'Waterloo, Ontario': the town is before it
                qual = qual or p
                region = region or (look if kind != "country" else None)
            continue
        towns = [c for c in info.get("candidates") or [] if c.get("kind") == "city"]
        if re.fullmatch(r"[^\W\d_]{3,}-[^\W\d_]{3,}", look) and not any(
                str(c.get("name") or "").lower().replace(" ", "-") == look.lower() for c in towns):  # 'Berlin-Neukölln': city, then district
            look = look.split("-")[0]
            towns = [c for c in geo.parse_place(look).get("candidates") or [] if c.get("kind") == "city"]
        if not towns or title_in(look):
            continue
        tries = [f"{look}, {qual}"] if qual else []
        if hint and any(c.get("country") == hint for c in towns):
            tries.append(f"{look}, {_COUNTRY_OF[hint]}")
        for t in tries + [look]:
            got = resolve(t)
            if got and got.get("city"):
                return got
    if qual and not region and qual.lower() in _CITY_STATES:
        return {"city": qual.title(), "country": qual.title()}
    got = resolve(region) if region else None
    return got if got and got.get("city") else None


def _find_place(text: str, lines: list[str], name_i: int | None, recent: dict | None,
                resolve: Callable[[str], dict | None]) -> dict | None:
    hint = _hint(text)
    m = _MOVE_RE.search(text[:4000])  # 'Relocating to Edinburgh in February'
    if m:
        got = _town(m.group("x"), resolve, None)
        if got:
            return got
    for ln in lines[:20]:
        m = _ADDR_LABEL_RE.match(ln)
        if m:
            got = _town(m.group("x"), resolve, hint)
            if got:
                return got
    for rx in (_WANTS_IN_RE, _I_LIVE_RE):  # 'I'm looking for work in Leeds as a barista', 'I live in Leeds'
        m = rx.search(text[:4000])
        got = _town(m.group("x"), resolve, hint) if m else None
        if got:
            return got
    if len(lines) > 2 and re.fullmatch(r"[^\W\d_]+", lines[-1]) and (
            re.match(r"(?:hi|hello|hey|dear|good\s+\w+)\b", lines[0], re.I)
            or any(lines[-1].lower() in e.lower().split("@")[0] for e in re.findall(r"[\w.+-]{1,60}@", text[:4000]))):
        lines = lines[:-1]  # 'Hello, ... / Sam': who wrote it, never a town
    bye = next((i for i, ln in enumerate(lines) if i and _BYE_RE.match(ln)), None)
    if bye is not None and bye >= len(lines) - 3:
        lines = lines[:bye]  # 'Thanks / Sam': a name, never a town
    end = min(_header_end(lines), 14)
    if name_i is not None:
        end = max(end, min(name_i + 5, len(lines)))
    for i, ln in enumerate(lines[:end]):
        if _SKIP_LINE_RE.match(ln) or _MESSAGE_RE.match(ln) or _is_section(ln) or _TARGET_LABEL_RE.match(ln):
            continue
        body = _URL_RE.sub(" | ", _PHONE_RE.sub(" | ", _EMAIL_RE.sub(" | ", ln)))
        if i == name_i:  # 'Shaz Iqbal - Luton': only what follows the name
            segs = _SPLIT_RE.split(body)
            body = ", ".join(segs[1:])
        if not body.strip(" |") or (len(body.split()) > 12 and not re.search(r"\d", body)):
            continue
        for chunk in re.split(r"\s*[|•·~→]\s*|\s//\s|\s\.\s|\s{3,}", body):
            got = _town(chunk, resolve, hint) if chunk.strip() else None
            if got:
                return got
    for ln in lines[:end]:  # '12 years on your doorstep in Kettering'
        m = re.search(r"\b(?:in|around|near)\s+(?P<x>[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+){0,2})", ln)
        got = _town(m.group("x"), resolve, hint) if m and not _is_section(ln) else None
        if got:
            return got
    # a PDF that lost its line breaks: the words just before the postcode ('14 Heol Isaf Wrexham LL13')
    m = re.search(r"((?:[A-Z][\w'-]+\s+){1,4})[A-Z]{1,2}\d{1,2}[A-Z]?(?:\s*\d[A-Z]{2})?\b", " ".join(lines[:4]))
    ws = m.group(1).split() if m else []
    for n in (3, 2, 1):
        got = _town(" ".join(ws[-n:]), resolve, hint) if len(ws) >= n else None
        if got:
            return got
    m = _LIVES_RE.search(text[:6000])
    if m:
        got = _town(m.group("x"), resolve, hint)
        if got:
            return got
    if recent:  # no address anywhere: the town of the current job ('Greenfield Pharmacy, Leicester')
        i = recent["i"]
        for ln in lines[i:i + 3]:
            tail = _RANGE_RE.sub(" ", ln).split(",", 1)
            for piece in ([tail[1]] if len(tail) > 1 else []) + [s for s in _SPLIT_RE.split(ln)[1:] if len(s.split()) <= 3]:
                got = _town(piece, resolve, hint)
                if got:
                    return got
    short = [ln for ln in lines if len(ln.split()) <= 3]  # a PDF that lost its layout: one word per line
    singles = [ln for ln in short if ln[:1].isupper()]
    if len(short) > 0.6 * len(lines) and len(lines) > 20:
        for ln in singles:
            got = None if _is_section(ln) or ln == (lines[name_i] if name_i is not None else None) else _town(ln, resolve, hint)
            if got:
                return got
    return None


# ------------------------------------------------------------------------------------------------ all of it
def read(text: str, resolve: Callable[[str], dict | None], today: dt.date | None = None) -> dict[str, Any]:
    text = _full_dates(str(text or "")[:MAX_CHARS])
    lines = _lines(text)
    # a LinkedIn paste ends with other people's posts and profiles
    cut = next((i for i, ln in enumerate(lines) if i > 5 and re.match(
        r"^(?:activity|people\s+(?:also\s+viewed|you\s+may\s+know)|more\s+profiles.*|[\d,]+\s+followers)$", ln, re.I)), None)
    lines = lines[:cut]
    text = "\n".join(lines)
    if not lines:
        return {"role": None, "role_from": None, "place": None, "level": None, "years": None}
    r = _find_role(text, lines)
    role, recent = r["role"], r["recent"]
    place = _find_place(text, lines, r["name_i"], recent, resolve)
    level, years = r["level"], None
    if role:
        changer = re.search(r"\bcareer[- ]chang|\bre-?training\b|\bre-?trained\b", text, re.I)
        changing = r["how"] == "target" and (r["change"] or changer or not recent or not _same(role, recent["title"]))
        if not changing:  # years teaching say nothing about a first UX job: then the level is asked, never guessed
            years = _years_between(lines, r["jobs"], role, today or dt.date.today())
            said = _said_years(text, role)
            if said is None and years is not None and years < 2 and r["level"] != "junior":
                started = [int(y) for ln in lines for y in re.findall(r"\b((?:19|20)\d\d)\b", ln)]
                if started and (today or dt.date.today()).year - min(started) >= 5:
                    years = None  # short gigs in a long history: ask, never call them junior
            years = said if said is not None else years
            level = _level_for(years) or level
            if r["level"] == "junior" and (years is None or years < 3):
                level = "junior"
        if level is None and re.search(r"\b(?:no\s+(?:paid\s+)?(?:work\s+)?experience|final[- ]year\s+student|recent(?:ly)?\s+graduated?|"
                                       r"school\s+leaver|left\s+school\s+this)\b", text, re.I):
            level = "junior"
    return {"role": role, "role_from": r["how"], "place": place, "level": level, "years": years}
