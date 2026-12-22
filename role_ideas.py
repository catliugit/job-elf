"""From what someone types to the job buttons that fit it best.

The job question used to take exactly one job title, so 'scientist or graphic design roles' lost its second half,
'something creative' became a job title, and 'idk' got a joke. ideas(text) reads those messages:

    'scientist or graphic design roles' -> buttons from both fields
    'scientist', 'engineer', 'marketing or events' -> the real job titles in that field
    'i like working with animals'       -> jobs with animals
    'idk', 'not sure', 'any job'        -> kind 'unsure' (ask what they enjoy)
    'graphic designer', 'nurse'         -> None: one clear job title, nothing to choose, carry on

No network, no LLM, no state. The agent decides when to ask and what to do with the pick.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Iterable

MAX_ROLES = 7  # + 'Something else' = 8 buttons, the most a card shows before '← Back'

# (key, what people type for the whole field, job titles people can tap, best known first).
# The pattern must match the WHOLE phrase once filler is removed: 'design' is a field, 'graphic designer' is a job.
_FIELDS: list[tuple[str, str, list[str]]] = [
    ("science", r"scien(?:ce|ces|tists?|tific)(?:\s+research)?|stem|scientific\s+research|research\s+scien\w+",
     ["Research scientist", "Data scientist", "Lab technician", "Biomedical scientist", "Environmental scientist",
      "Chemist", "Research assistant"]),
    ("lab", r"labs?|laborator(?:y|ies)", ["Lab technician", "Lab assistant", "Biomedical scientist", "Research assistant",
                                          "Quality control analyst", "Research scientist"]),
    ("research", r"research(?:ers?)?|academi[ac]", ["Research assistant", "Research associate", "Research scientist",
                                                    "User researcher", "Market research analyst", "Policy researcher"]),
    ("biology", r"biolog(?:y|ical|ist)|life\s+sciences?|biotech(?:nology)?|genetics|microbiology|biochemistry|"
                r"biomedical(?:\s+science)?|neuroscience",
     ["Research scientist", "Lab technician", "Biomedical scientist", "Research assistant", "Clinical research associate",
      "Ecologist", "Bioinformatician"]),
    ("chemistry", r"chemistry|chemicals?", ["Chemist", "Lab technician", "Research scientist", "Quality control analyst",
                                            "Chemical engineer", "Process engineer"]),
    ("physics", r"physics|astronomy|space|astrophysics", ["Research scientist", "Data scientist", "Physicist",
                                                          "Systems engineer", "Aerospace engineer", "Physics teacher"]),
    ("environment", r"environment(?:al)?|sustainab(?:le|ility)|climate(?:\s+change)?|ecology|conservation|"
                    r"renewables?|green\s+energy|renewable\s+energy|nature",
     ["Sustainability manager", "Environmental consultant", "Ecologist", "Environmental scientist", "Energy analyst",
      "Conservation officer", "Park ranger"]),
    ("psychology", r"psycholog(?:y|ical)|counsell?ing|therapy|mental\s+health",
     ["Assistant psychologist", "Psychologist", "Counsellor", "Mental health support worker", "Therapist",
      "Support worker"]),
    ("maths", r"maths?|mathematics|statistics|numbers|economics", ["Data analyst", "Accountant", "Actuary", "Economist",
                                                                    "Statistician", "Finance analyst", "Maths teacher"]),
    # --- design and creative ---
    ("graphic design", r"graphics?(?:\s+design(?:ing)?)?|visual\s+design|branding|brand\s+design|illustrat(?:ion|or)",
     ["Graphic designer", "Brand designer", "Junior designer", "Visual designer", "UX designer", "Motion designer",
      "Illustrator"]),
    ("design", r"design(?:ers?|ing)?", ["Graphic designer", "UX designer", "Product designer", "Interior designer",
                                        "Brand designer", "Web designer", "Fashion designer"]),
    ("ux", r"ux(?:\s*[/&]\s*ui)?(?:\s+design)?|ui(?:\s*[/&]\s*ux)?(?:\s+design)?|user\s+experience(?:\s+design)?",
     ["UX designer", "Product designer", "UX researcher", "UI designer", "Service designer", "Content designer"]),
    ("creative", r"creativ(?:e|ity|es)(?:\s+(?:industries|arts|stuff|things))?|arts?|art\s+and\s+design|artists?|"
                 r"drawing|painting",
     ["Graphic designer", "Content creator", "Copywriter", "Video editor", "Illustrator", "Photographer",
      "Art director"]),
    ("fashion", r"fashion|clothes|clothing|styling|textiles?|luxury", ["Fashion designer", "Visual merchandiser",
                                                                       "Fashion buyer", "Merchandiser", "Stylist",
                                                                       "Sales assistant", "Garment technologist"]),
    ("interiors", r"interiors?(?:\s+design)?", ["Interior designer", "Visual merchandiser", "Design assistant",
                                                "Architectural designer", "Project manager"]),
    ("architecture", r"architecture|architectural(?:\s+design)?", ["Architect", "Architectural assistant",
                                                                   "Architectural technician", "Interior designer",
                                                                   "Urban designer", "BIM coordinator"]),
    ("video", r"videos?|videography|film(?:s|ing|\s*making)?|tv|television|movies|animation|photography|photos?|"
              r"video\s+(?:editing|production)|media\s+production",
     ["Video editor", "Videographer", "Photographer", "Producer", "Motion designer", "Animator", "Production assistant"]),
    ("media", r"media|broadcast(?:ing)?|radio|journalism|publishing|podcasts?",
     ["Content producer", "Journalist", "Editor", "Social media manager", "Production assistant", "Video editor",
      "Editorial assistant"]),
    ("writing", r"writ(?:ing|ers?)|content(?:\s+writing)?|copywriting|editing|editorial|books|reading",
     ["Copywriter", "Content writer", "Editor", "Technical writer", "Content designer", "Editorial assistant",
      "Librarian"]),
    ("music", r"music|theatre|theater|performing\s+arts|dance|dancing|acting",
     ["Music teacher", "Sound engineer", "Event coordinator", "Stage manager", "Dance teacher", "Producer"]),
    ("games", r"(?:video\s+)?gam(?:es?|ing)(?:\s+(?:design|development))?", ["Game designer", "Game developer",
                                                                            "3D artist", "QA tester", "Producer",
                                                                            "Community manager"]),
    # --- technology ---
    ("engineering", r"engineer(?:s|ing)?", ["Software engineer", "Mechanical engineer", "Electrical engineer",
                                            "Civil engineer", "Data engineer", "Project engineer",
                                            "Maintenance engineer"]),
    ("software", r"software(?:\s+(?:engineering|development))?|cod(?:ing|e)|programm(?:ing|er)|development|developers?|"
                 r"dev|web(?:\s+(?:development|design))?|apps?",
     ["Software engineer", "Frontend developer", "Backend developer", "Full stack developer", "Web developer",
      "Mobile developer", "QA engineer"]),
    ("tech", r"tech(?:nology)?|computers?|computing|computer\s+science|it(?=\s*$)|i\.t\.?|information\s+technology",
     ["Software engineer", "IT support", "Data analyst", "Product manager", "UX designer", "QA tester",
      "Cyber security analyst"]),
    ("cyber", r"cyber(?:\s*security)?|information\s+security|hacking", ["Cyber security analyst", "Security engineer",
                                                                        "SOC analyst", "Penetration tester",
                                                                        "IT support"]),
    ("data", r"data|analytics|data\s+(?:analysis|analytics|science|engineering)|statistics",
     ["Data analyst", "Data scientist", "Data engineer", "BI analyst", "Analytics engineer", "Product analyst"]),
    ("ai", r"ai|a\.i\.?|artificial\s+intelligence|machine\s+learning|ml|robotics|robots?|llms?",
     ["Machine learning engineer", "AI engineer", "Data scientist", "Research scientist", "Robotics engineer",
      "AI product manager"]),
    ("analyst", r"analysts?|analysis", ["Data analyst", "Business analyst", "Financial analyst", "Operations analyst",
                                        "Risk analyst", "Policy analyst"]),
    # --- business ---
    ("marketing", r"marketing|advertising|digital\s+marketing|seo|growth",
     ["Marketing executive", "Marketing assistant", "Social media manager", "Marketing manager", "Content creator",
      "SEO specialist", "Growth marketer"]),
    ("social media", r"social(?:\s+media)?|influencers?|content\s+creation|instagram",
     ["Social media manager", "Content creator", "Community manager", "Social media executive", "Marketing assistant",
      "Influencer marketing manager"]),
    ("pr", r"pr|public\s+relations|communications?|comms",
     ["Communications officer", "PR account executive", "Communications manager", "Content writer", "Press officer"]),
    ("events", r"events?(?:\s+(?:planning|management|coordination|organi[sz]ing|industry))?|weddings?|"
               r"planning\s+(?:events|parties)|party\s+planning",
     ["Event coordinator", "Event manager", "Events assistant", "Conference producer", "Hospitality manager",
      "Venue manager"]),
    ("sales", r"sales|selling|business\s+development", ["Sales executive", "Account manager", "Sales assistant",
                                                        "Business development manager", "Account executive",
                                                        "Sales representative"]),
    ("product", r"products?(?:\s+management)?", ["Product manager", "Product owner", "Product designer",
                                                 "Product analyst", "Product marketing manager"]),
    ("projects", r"projects?(?:\s+management)?", ["Project manager", "Project coordinator", "Programme manager",
                                                  "Delivery manager", "Project assistant", "Scrum master"]),
    ("management", r"managers?|management|leadership|supervisors?|team\s+leaders?|business(?:\s+management)?",
     ["Project manager", "Operations manager", "Product manager", "Store manager", "Office manager",
      "Account manager", "Marketing manager"]),
    ("operations", r"operations?|ops|logistics|supply\s+chain|procurement|purchasing",
     ["Operations manager", "Logistics coordinator", "Supply chain analyst", "Operations assistant", "Buyer",
      "Warehouse manager"]),
    ("consulting", r"consult(?:ing|ancy|ants?)|strategy", ["Management consultant", "Business analyst",
                                                           "Strategy analyst", "Technology consultant",
                                                           "Associate consultant"]),
    ("hr", r"hr|human\s+resources|recruit(?:ment|ing)|people\s+(?:ops|operations|team)|talent",
     ["HR assistant", "HR advisor", "Recruiter", "HR manager", "Talent acquisition", "People partner"]),
    ("office", r"office(?:\s+(?:work|based|admin))?|admin(?:istrat(?:ion|ive))?|clerical|organi[sz]ing(?:\s+things)?|"
               r"paperwork|desk|assistants?|coordinators?|officers?|executives?",
     ["Admin assistant", "Receptionist", "Office manager", "Executive assistant", "Data entry", "Customer service advisor",
      "Project coordinator"]),
    ("customer service", r"customer\s+(?:service|support|care)s?|call\s+cent(?:re|er)s?|client\s+services?",
     ["Customer service advisor", "Customer support", "Customer success manager", "Call centre agent", "Receptionist",
      "Technical support"]),
    ("finance", r"financ(?:e|ial)(?:\s+services)?|bank(?:ing|s)?|account(?:ing|ancy|s)|investments?|money|fintech|"
                r"tax|audit(?:ing)?|trading",
     ["Accountant", "Financial analyst", "Accounts assistant", "Bookkeeper", "Finance manager", "Auditor",
      "Investment analyst"]),
    ("insurance", r"insurance", ["Underwriter", "Claims handler", "Insurance advisor", "Actuary", "Risk analyst"]),
    ("law", r"law|legal|lawyers?", ["Paralegal", "Solicitor", "Legal assistant", "Legal counsel", "Legal secretary",
                                    "Compliance officer"]),
    ("property", r"property|real\s+estate|housing|estate\s+agen\w+", ["Estate agent", "Property manager",
                                                                       "Lettings negotiator", "Surveyor",
                                                                       "Housing officer", "Facilities manager"]),
    ("charity", r"charit(?:y|ies)|non[- ]?profits?|ngos?|volunteering|third\s+sector|making\s+a\s+difference",
     ["Fundraiser", "Charity manager", "Programme officer", "Support worker", "Volunteer coordinator",
      "Communications officer", "Community manager"]),
    ("policy", r"polic(?:y|ies)|politics|government|public\s+sector|civil\s+service|council|international\s+relations",
     ["Policy advisor", "Policy officer", "Research assistant", "Public affairs", "Programme officer",
      "Planning officer"]),
    # --- health, care, education ---
    ("healthcare", r"health(?:\s*care)?|medic(?:al|ine)|nhs|hospitals?|clinical|public\s+health",
     ["Healthcare assistant", "Nurse", "Pharmacist", "Physiotherapist", "Doctor", "Medical secretary",
      "Paramedic"]),
    ("nursing", r"nursing|midwifery", ["Registered nurse", "Healthcare assistant", "Midwife", "Mental health nurse",
                                       "Community nurse", "Dental nurse"]),
    ("care", r"car(?:e|ing)(?:\s+(?:work|homes?|sector))?|social\s+care|help(?:ing)?\s+(?:people|others)|social\s+work|"
             r"support\s+work|elderly(?:\s+(?:people|care))?|old(?:er)?\s+people|disabled\s+people",
     ["Care assistant", "Support worker", "Healthcare assistant", "Social worker", "Nurse", "Youth worker",
      "Teaching assistant"]),
    ("pharmacy", r"pharma(?:cy|ceuticals?)?", ["Pharmacist", "Pharmacy technician", "Dispenser", "Pharmacy assistant",
                                               "Clinical research associate", "Regulatory affairs"]),
    ("dental", r"dent(?:al|istry)", ["Dental nurse", "Dentist", "Dental hygienist", "Dental receptionist"]),
    ("animals", r"animals?|pets?|dogs?|cats?|horses?|wildlife|vet(?:s|erinary)?|zoos?",
     ["Veterinary nurse", "Animal care assistant", "Veterinary surgeon", "Dog groomer", "Kennel assistant",
      "Zookeeper", "Ecologist"]),
    ("fitness", r"fitness|sports?|gyms?|football|coaching|exercise", ["Personal trainer", "Fitness instructor",
                                                                      "Sports coach", "PE teacher",
                                                                      "Leisure assistant", "Physiotherapist"]),
    ("beauty", r"beauty|hair(?:dressing)?|make-?up|cosmetics|skincare|nails|spa", ["Beauty therapist", "Hairdresser",
                                                                                 "Beauty advisor", "Stylist",
                                                                                 "Spa therapist", "Barber"]),
    ("children", r"child(?:ren|care)?|kids?|bab(?:y|ies)|toddlers|early\s+years|nurser(?:y|ies)|young\s+people|"
                 r"teenagers|youth",
     ["Teaching assistant", "Nursery practitioner", "Primary teacher", "Youth worker", "Nanny",
      "Family support worker", "Early years educator"]),
    ("education", r"educat(?:ion|ional|ing)|teaching|schools?|tutoring|training|universit(?:y|ies)",
     ["Teacher", "Teaching assistant", "Tutor", "Lecturer", "Learning support assistant", "Trainer",
      "School administrator"]),
    ("languages", r"languages?|translat(?:ion|ing)|interpreting|linguistics", ["Translator", "Language teacher",
                                                                               "Interpreter", "Localization manager",
                                                                               "English teacher",
                                                                               "Customer support"]),
    # --- hands-on, service, travel ---
    ("retail", r"retail|shops?(?:\s+work)?|stores?|supermarkets?", ["Retail assistant", "Sales assistant",
                                                                   "Store manager", "Visual merchandiser", "Cashier",
                                                                   "Supervisor"]),
    ("hospitality", r"hospitality|hotels?|restaurants?|bars?|pubs?|caf[eé]s?|coffee(?:\s+shops?)?|catering",
     ["Barista", "Waiter", "Chef", "Bartender", "Hotel receptionist", "Restaurant manager", "Kitchen assistant"]),
    ("food", r"food|cook(?:ing)?|bak(?:ing|ery)|kitchens?", ["Chef", "Baker", "Kitchen assistant", "Cook", "Barista",
                                                             "Food technologist", "Pastry chef"]),
    ("trades", r"trades?|construction|building(?:\s+(?:sites?|things|work))?|hands[- ]?on(?:\s+work)?|manual(?:\s+work)?|"
               r"working\s+with\s+my\s+hands|my\s+hands|physical(?:\s+work)?|diy|fixing\s+things|making\s+things",
     ["Electrician", "Plumber", "Carpenter", "Labourer", "Maintenance technician", "Mechanic", "Site manager"]),
    ("cars", r"cars?|vehicles?|automotive|motors?|mechanics?", ["Vehicle technician", "Mechanic", "Car sales executive",
                                                                "Automotive engineer", "MOT tester", "Delivery driver"]),
    ("driving", r"driv(?:ing|ers?)|transport|deliver(?:y|ies)|trucks?|lorr(?:y|ies)|vans?",
     ["Delivery driver", "HGV driver", "Van driver", "Bus driver", "Transport manager", "Courier"]),
    ("warehouse", r"warehous(?:e|es|ing)(?:\s+work)?|factor(?:y|ies)|manufacturing|production",
     ["Warehouse operative", "Production operative", "Forklift driver", "Picker packer", "Machine operator",
      "Warehouse supervisor"]),
    ("security", r"security|police|army|military|armed\s+forces", ["Security officer", "Door supervisor",
                                                                   "Security manager", "Police officer",
                                                                   "CCTV operator", "Fraud analyst"]),
    ("cleaning", r"clean(?:ing)?|housekeeping", ["Cleaner", "Housekeeper", "Cleaning supervisor", "Caretaker",
                                                 "Facilities assistant"]),
    ("outdoors", r"outdoors?|outside|being\s+outside|garden(?:s|ing)?|plants?|farm(?:s|ing)?|agriculture|flowers|landscap\w+",
     ["Gardener", "Landscaper", "Groundskeeper", "Park ranger", "Farm worker", "Ecologist", "Florist"]),
    ("travel", r"travel(?:l?ing)?|tourism|airports?|airlines?|aviation|planes?|flying",
     ["Travel consultant", "Cabin crew", "Tour guide", "Airport customer service", "Hotel receptionist",
      "Pilot", "Aircraft technician"]),
    ("people", r"(?:talking\s+to\s+|meeting\s+)?people|helping(?:\s+customers)?|sales\s+and\s+people",
     ["Customer service advisor", "Receptionist", "Sales assistant", "Support worker", "Recruiter", "Account manager",
      "Care assistant"]),
]
_COMPILED = [(k, re.compile(rf"(?:{p})", re.I), roles) for k, p, roles in _FIELDS]
_ROLES_OF = {k: roles for k, _p, roles in _FIELDS}
_TITLES = {r.lower() for _k, _p, roles in _FIELDS for r in roles}  # 'content creator': known here even if not elsewhere
_FIELD_OF = {"nurse": "nursing", "carer": "care", "cleaner": "cleaning", "doctor": "healthcare"}  # the plain names
# A bare head noun is a real (very wide) search too, so 'Any scientist job' stays one tap away.
_HEADS = {"scientist", "engineer", "designer", "analyst", "manager", "developer", "consultant", "assistant", "driver",
          "researcher", "coordinator", "supervisor", "writer", "artist", "lawyer", "officer", "executive"}

# What to ask someone who doesn't know yet. Each label is itself understood by ideas().
ENJOY = ["Helping people", "Working with children", "Being creative", "Computers & tech", "Numbers & data",
         "Hands-on work", "Organising things", "Animals & outdoors"]
_ENJOY_KEYS = {"helping people": ["care"], "working with children": ["children"], "being creative": ["creative"],
               "computers & tech": ["tech"], "numbers & data": ["maths"], "hands-on work": ["trades"],
               "organising things": ["office"], "animals & outdoors": ["animals", "outdoors"]}
UNSURE_LABEL = "Not sure yet"
OTHER_LABEL = "Something else"

_UNSURE_RE = re.compile(
    r"^\s*(?:(?:hi|hey|hello|um+|hm+|well|honestly|tbh|sorry|ok(?:ay)?|lol|so|just)[\s,.!]+)*"
    r"(?:(?:i\s+(?:really\s+|honestly\s+)?(?:do\s*n[o']?t|don'?t|dont)\s+(?:really\s+|even\s+)?(?:know|mind|care)|(?:i\s+)?(?:can\s*not|can'?t)\s+(?:decide|choose)|idk|idc|"
    r"dunno|i'?m\s+(?:not\s+(?:really\s+|too\s+|so\s+|very\s+)?sure|unsure|open|flexible|lost|undecided|confused)|"
    r"(?:not|un)\s*(?:really\s+|too\s+|so\s+)?sure|no\s+(?:clue|idea|preference)|undecided|whatever|surprise\s+me|"
    r"open\s+to\s+(?:any\w*|all\w*|whatever)|not\s+a\s+clue|can'?t\s+decide|help\s+me\s+(?:decide|choose|pick)|"
    r"(?:i(?:'?ll|\s+will)\s+(?:do|take)\s+|i\s+(?:want|need)\s+)?any(?:thing|\s+(?:jobs?|roles?|work))?(?:\s+(?:really|is\s+fine|at\s+all))?|"
    r"something\s+else|none\s+of\s+(?:these|them|those)|other|skip|"
    r"what\s+(?:jobs?|roles?|work)\s+(?:can|could|should|would)\s+i\s+(?:do|get|apply\s+for|try)|"
    r"(?:which|what)\s+(?:jobs?|roles?)\s+(?:suits?|fits?|is\s+(?:right|best)\s+for)\s+me))"
    r"(?:[\s,]+(?:yet|really|tbh|honestly|lol|sorry|though|atm|to\s+be\s+honest|what\s+(?:job|role|work|kind|sort|type|to|i)\b.*|"
    r"which\s+(?:job|role|one)\b.*|about\s+(?:the\s+|my\s+)?(?:job|role|career)\b.*|help(?:\s+me)?|please|pls|"
    r"what\s+i\s+want.*|for\s+now|i\s+guess))*\s*[.!?…]*\s*$", re.I)
_UNSURE_LEAD_RE = re.compile(
    r"^\s*(?:(?:um+|hm+|well|honestly|tbh)[\s,.]+)*(?:i'?m\s+)?(?:idk|dunno|(?:not|un)\s*(?:really\s+)?sure(?:\s+yet)?|"
    r"i\s+(?:do\s*n[o']?t|don'?t|dont)\s+(?:really\s+)?know(?:\s+yet)?|(?:i\s+)?(?:can\s*not|can'?t)\s+(?:decide|choose|pick)(?:\s+between)?|no\s+idea)\s*(?:[,.;:…-]+|\s+but\b|\s+maybe\b|\s+)\s*",
    re.I)

# Filler around the thing they want: 'im looking for ... roles', 'something in ...', 'i want to work in ...'
_LEAD_RE = re.compile(
    r"^\s*(?:(?:hi|hey|hello|ok(?:ay)?|um+|hm+|well|so|yes|yeah|yh|actually|maybe|perhaps|possibly|probably|either|both|"
    r"like|just|really|honestly|please|pls|but|and|or|also|even|i\s+(?:think|guess|suppose)|"
    r"(?:i\s*(?:'?m|\s+am)|im|we'?re)\s+(?:currently\s+|also\s+|just\s+|really\s+|mainly\s+|mostly\s+)*(?:looking|searching|hunting|hoping|interested|keen|"
    r"open|after|into|good|great|passionate|torn|deciding|thinking)|looking|searching|interested|keen|"
    r"i\s*(?:'?d|\s+would)\s+(?:really\s+|also\s+)?(?:like|love|prefer|want)|i\s+(?:really\s+|also\s+|just\s+)?(?:want|need|wanna|like|love|enjoy|"
    r"prefer|fancy|studied|study|did|have)|(?:my\s+|a\s+)?(?:degree|background|qualification|diploma|masters?|msc|bsc|ba)\s+(?:is\s+)?in|wanna|want|need|show\s+me|find\s+me|give\s+me|get\s+me|"
    r"to\s+(?:work|be|become|do|get|find|go|try)|work(?:ing)?|be(?:ing|come)?|do(?:ing)?|get(?:ting)?|try(?:ing)?|"
    r"a\s+(?:job|role|career|position)|jobs?|roles?|careers?|positions?|"
    r"for|in|into|with|about|at|as|on|to|around|between|of|the|my|an?|some|any|new|good|part[- ]?time|full[- ]?time|"
    r"something|somthing|someting|smth|anything|stuff|things?|related|involving|kind\s+of|sort\s+of|type\s+of|i)\b[\s,.!:]*)+", re.I)
_TAIL_RE = re.compile(
    r"(?:[\s,]*\b(?:jobs?|roles?|positions?|careers?|vacanc(?:y|ies)|openings?|opportunit(?:y|ies)|work|stuff|things?|"
    r"industry|sector|field|area|related|based|type|kind|please|pls|thanks|thx|maybe|ideally|or\s+something(?:\s+like\s+that)?|"
    r"or\s+similar|etc|instead|too|as\s+well|side|world|space(?=\s*$)(?<!\bspace)|if\s+possible|i\s+(?:think|guess))\b\.?)+\s*[.!?…]*\s*$",
    re.I)
_LEVEL_LEAD_RE = re.compile(r"^(?:(?:entry|junior|mid|senior)[- ]level|entry|junior|senior|graduate|grad|trainee|"
                            r"intern(?:ship)?|apprentice(?:ship)?|lead|experienced|qualified)\s+", re.I)
# 'i like working with animals', 'I'm good with computers and I want to be outside': feelings, never a job title
_FEEL_RE = re.compile(
    r"\b(?:i\s+(?:really\s+|also\s+|do\s+|just\s+)*(?:like|love|enjoy|adore)|i\s*'?a?m\s+(?:really\s+|very\s+|quite\s+)*(?:good|great|passionate|"
    r"interested|into|keen)|(?:want|like|love|prefer|hoping|looking)\s+to\s+(?:work|be|help|make|do|get\s+into|go\s+into)|"
    r"(?:something|anything|jobs?|work|working|role|career)\s+(?:\w+\s+){0,2}?(?:with|in|involving|around|about|to\s+do\s+with|related\s+to)|"
    r"something|somthing|someting|smth|anything|passion(?:ate)?|interests?|hobb(?:y|ies))\b", re.I)
_SPLIT_OR = re.compile(r"\s*(?:,\s*)?\b(?:or(?:\s+(?:maybe|even|perhaps|possibly|else))?|and/or|maybe|vs\.?|versus|otherwise)\b\s*", re.I)
_SPLIT_SOFT = re.compile(r"\s*(?:,|;|\s/\s|/|\s&\s|\s\+\s|\band(?:\s+(?:also|maybe))?\b|\bas\s+well\s+as\b|\balso\b|\bplus\b)\s*", re.I)


def _strip(phrase: str) -> str:
    """'im looking for scientist roles' -> 'scientist'; keeps the text when nothing would be left."""
    p = " ".join(str(phrase or "").split()).strip(" .!?…,;:-")
    for _ in range(3):
        before = p
        p = _LEAD_RE.sub("", p).strip(" .!?…,;:-") or p
        p = _TAIL_RE.sub("", p).strip(" .!?…,;:-") or p
        if p == before:
            break
    return p


def _field(phrase: str) -> str | None:
    p = _LEVEL_LEAD_RE.sub("", phrase).strip()
    for key, rx, _roles in _COMPILED:
        if p and rx.fullmatch(p):
            return key
    return None


def _field_of_role(role: str) -> str | None:
    """The field a job title belongs to ('graphic designer' -> 'graphic design'), for a few related buttons."""
    low = role.lower().strip()
    if _FIELD_OF.get(low) in _ROLES_OF:
        return _FIELD_OF[low]
    found = []
    for key, rx, roles in _COMPILED:
        lows = [r.lower() for r in roles]
        if low in lows:
            # the field named in the title first ('software engineer' -> software, not all engineering)
            named = key in low or any(rx.fullmatch(w) for w in low.split()[:-1])
            found.append((not named, lows.index(low), key))
    if found:
        return min(found)[2]
    return next((k for k, rx, _r in _COMPILED if any(rx.fullmatch(w) for w in low.split()[:-1])), None)


def _tidy(role: str) -> str:
    ws = [w if (w.isupper() and len(w) > 1) else w.lower() for w in role.split()]
    s = " ".join(ws)
    s = re.sub(r"\b(?:ux|ui|hr|it|qa|pr|bi|ai|hgv|seo|pe|cctv|mot)\b", lambda m: m.group(0).upper(), s, flags=re.I)
    return s[:1].upper() + s[1:]


def _singular(role: str) -> str:
    """'graphic designers' -> 'graphic designer' (only a plain plural job noun)."""
    return re.sub(r"(?<=[a-z]{3})(?<!s)s$", "", role) if re.search(r"(?:er|or|ist|ian|ant|se|ef|eer)s$", role, re.I) else role


# two words, one trade: never offered as a choice between them
_ONE_JOB_RE = re.compile(r"painters?\s*(?:and|&|/)\s*decorators?|plumb(?:er|ing)\s*(?:and|&)\s*heating\s+engineers?|hair\s*(?:and|&)\s*beauty\s+"
                         r"(?:therapist|stylist)s?|food\s*(?:and|&)\s*beverage\s+\w+|bar\s*(?:and|&)\s*(?:waiting|floor)\s+staff|"
                         r"heating\s*(?:and|&)\s*(?:gas|plumbing)\s+engineers?", re.I)


def _parts(text: str, is_role: Callable[[str], bool]) -> list[tuple[str, str]]:
    """[(kind, value)]: kind 'field' (value = field key) or 'role' (value = a job title). [] when not understood."""
    def read(phrase: str) -> tuple[str, str] | None:
        p = _strip(phrase)
        if not p:
            return None
        r = _LEVEL_LEAD_RE.sub("", p).strip()
        if re.search(r"\b(?:is|am|are|was|my|his|her|wife|husband|partner's)\b", r, re.I):
            return None  # 'I am a chef and my wife is a nurse' is a sentence, never two job titles
        if r.lower() not in _HEADS and (r.lower() in _TITLES or _ONE_JOB_RE.fullmatch(r)):
            return "role", _tidy(_singular(r))  # 'research scientist', 'illustrator': one exact job; 'scientist' is many
        f = _field(p)
        if f:
            return "field", f
        if r and len(r.split()) <= 4 and (r.lower() in _TITLES or is_role(r)) and not _FEEL_RE.search(phrase if phrase.strip() == p else p):
            return "role", _tidy(_singular(r))
        return None

    one_job = _ONE_JOB_RE.search(text)
    if one_job and not re.search(r"\bor\b", text, re.I):  # 'painter and decorator jobs Ohio'
        return [("role", _tidy(_singular(one_job.group(0))))]
    whole = read(text)
    if whole and (whole[0] == "field" or not (_SPLIT_OR.search(_strip(text)) or _SPLIT_SOFT.search(_strip(text)))):
        return [whole]
    chunks = [c for c in _SPLIT_OR.split(_strip(text)) if c and c.strip(" ,.!?")]
    out: list[tuple[str, str]] = []
    for c in chunks:
        subs = [x for x in _SPLIT_SOFT.split(c) if x and x.strip(" ,.!?")]
        if len(subs) > 1 and not _field(_strip(c)):  # 'chef, baker', 'nurse / carer', 'nurse and midwife'
            got = [read(x) for x in subs]
            # 'health and safety officer', 'research and development engineer': one title with a shared last word
            shared = got[-1] is not None and got[-1][0] == "role" and len(_strip(subs[-1]).split()) > 1 \
                and not (got[0] and got[0][0] == "role")
            if all(got) and not shared:
                out += [g for g in got if g]
                continue
        one = read(c)
        out.append(one if one else ("unread", c))
    # 'graphic or web designer': the shared last word completes the first half
    if len(out) > 1 and out[-1][0] == "role":
        tail = out[-1][1].split()[-1]
        for i, (k, v) in enumerate(out[:-1]):
            if k == "unread" and is_role(f"{_strip(v)} {tail}") and len(_strip(v).split()) <= 2:
                out[i] = ("role", _tidy(f"{_strip(v)} {tail}"))
    read_ones = [p for p in out if p[0] != "unread"]
    if len(read_ones) >= 2 or (read_ones and len(read_ones) == len(out)):
        return list(dict.fromkeys(read_ones))
    return [whole] if whole else []  # 'health and safety officer': one title after all


# 'dont want to work with kids', 'i cant do nights': everything up to the next 'but' or comma is what they don't want
_DISLIKE_RE = re.compile(r"\b(?:i\s+)?(?:(?:really\s+)?(?:do\s*n[o']?t|don'?t|dont|would\s*n[o']?t|wouldn'?t|wouldnt)\s+(?:really\s+)?(?:want|like|enjoy|love|fancy|wanna|work|do)|"
                         r"can\s*not|can'?t|cant|hate|dislike|never|avoid|sick\s+of|tired\s+of|anything\s+but)\b(?:(?!\bbut\b|\bthough\b|\bi\s+(?:like|love|enjoy|want)\b|\band\s+(?:want|like|love|enjoy|would|prefer)\b)[^,.;!?\n])*", re.I)


def _feelings(text: str) -> list[tuple[str, str]]:
    """Fields named inside a sentence about what they enjoy: 'i like working with animals and being outside'."""
    if not _FEEL_RE.search(text):
        return []
    low = " " + re.sub(r"[^a-z0-9&/' -]+", " , ", text.lower()) + " "
    low = re.sub(r"\b(?:do\s*n[o']?t|don'?t|dont)\s+mind\b", "like", low)
    low = _DISLIKE_RE.sub(" , ", low)
    low = re.sub(r"\b(?:not|no|without)\s+(?:\w+\s+){0,2}?\w+", " , ", low)
    hits: list[tuple[int, int, str]] = []
    for key, rx, _roles in _COMPILED:
        for m in re.finditer(rf"(?<![\w-])(?:{rx.pattern})(?![\w-])", low, re.I):
            if m.group(0).strip():
                hits.append((m.start(), m.end(), key))
    keep: list[tuple[int, int, str]] = []
    for h in sorted(hits, key=lambda x: (-(x[1] - x[0]), x[0])):  # the longest phrase wins ('social media' over 'media')
        if not any(h[0] < k[1] and k[0] < h[1] for k in keep):
            keep.append(h)
    found: dict[str, str] = {}
    for a, b, k in sorted(keep):
        found.setdefault(k, low[a:b].strip())
    weak = {"people", "management", "operations"}  # 'good with people' says little next to a real field
    return ([(k, w) for k, w in found.items() if k not in weak] or list(found.items()))[:3]


def _spread(groups: list[list[str]], n: int = MAX_ROLES) -> list[str]:
    """Up to n titles, shared fairly between the things they named, each group kept together, no repeats."""
    seen: set[str] = set()
    clean: list[list[str]] = []
    for g in groups:
        clean.append([r for r in g if not (r.lower() in seen or seen.add(r.lower()))])
    take = [0] * len(clean)
    while sum(take) < n and any(take[i] < len(g) for i, g in enumerate(clean)):
        for i, g in enumerate(clean):
            if take[i] < len(g) and sum(take) < n:
                take[i] += 1
    return [r for i, g in enumerate(clean) for r in g[:take[i]]]


def is_unsure(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and len(t) <= 160 and (t.lower() == UNSURE_LABEL.lower() or bool(_UNSURE_RE.match(t)))


def ideas(text: str, is_role: Callable[[str], bool], has_jobs: Callable[[str], bool] | None = None) -> dict[str, Any] | None:
    """{'kind': 'unsure'} | {'kind': 'pick', 'said': 'scientist or graphic design', 'roles': [...], 'any': 'scientist'}
    or None when the text is one clear job title, or nothing I recognise."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > 240:
        return None
    if is_unsure(t):
        return {"kind": "unsure"}
    t = re.sub(r"^i\s+(?:do\s*n[o']?t|don'?t|dont)\s+mind\s+(?=\w)", "", t, flags=re.I)  # 'i dont mind cleaning or kitchen work'
    lead = _UNSURE_LEAD_RE.match(t)
    unsure_lead = bool(lead and t[lead.end():].strip())
    if unsure_lead:
        t = t[lead.end():]  # 'not sure, maybe marketing or events'
    enjoy = _ENJOY_KEYS.get(t.lower())
    dislikes = None if enjoy else _DISLIKE_RE.search(re.sub(r"\b(?:do\s*n[o']?t|don'?t|dont)\s+mind\b", "like", t))
    parts = [("field", k) for k in enjoy] if enjoy else [] if dislikes else _parts(t, is_role)
    # 'software engineer jobs in Remote Europe': a job and a place, never 'jobs in software' as an interest
    named = re.match(r"^(?P<x>.{3,60}?)\s+(?:jobs?|roles?|positions?|work)\s+(?:in|at|near|around|with)\b", _strip(t) or t, re.I)
    felt = [] if parts or (named and is_role(_LEVEL_LEAD_RE.sub("", _strip(named.group("x"))))) else _feelings(t)
    if felt:
        parts = [("field", k) for k, _w in felt]
    if not parts:
        return {"kind": "unsure"} if unsure_lead or (
            dislikes and (_FEEL_RE.search(t) or re.match(r"(?:i\s+)?(?:really\s+)?(?:hate|dislike)\b", t, re.I))) else None
    if len(parts) == 1 and parts[0][0] == "role":
        return None  # one clear job title: nothing to choose
    groups = []
    for kind, value in parts:
        if kind == "field":
            groups.append(list(_ROLES_OF[value]))
        else:
            near = _ROLES_OF.get(_field_of_role(value) or "", [])
            groups.append([value] + [r for r in near if r.lower() != value.lower()][:2])
    if has_jobs is not None:  # titles with live jobs first; the job they named stays in front
        groups = [sorted(g, key=lambda r, g=g, gi=gi: not (has_jobs(r) or (parts[gi][0] == "role" and r == g[0])))
                  for gi, g in enumerate(groups)]
    said = t if enjoy else " and ".join(w for _k, w in felt) if felt else _strip(t)
    head = _singular(_LEVEL_LEAD_RE.sub("", said).lower())
    any_role = head if len(parts) == 1 and head in _HEADS else None
    return {"kind": "pick", "said": said, "roles": _spread(groups, MAX_ROLES - (1 if any_role else 0)), "any": any_role,
            "n": len(parts), "felt": bool(felt or enjoy or unsure_lead)}


def related(role: str, has_jobs: Callable[[str], bool] | None = None, n: int = 5) -> list[str]:
    """The job itself, then the jobs closest to it: for a CV ('Midwife' -> Midwife, Registered nurse, ...)."""
    near = [r for r in _ROLES_OF.get(_field_of_role(role) or "", []) if r.lower() != role.lower()]
    if has_jobs is not None:
        near.sort(key=lambda r: not has_jobs(r))
    return [role] + near[:n - 1]


def all_titles() -> list[str]:
    return list(dict.fromkeys(r for _k, _p, roles in _FIELDS for r in roles))


# ---------------------------------------------------------------- which of these titles are being hired for right now
_LIVE_TTL_SECONDS = 1800.0
_live: dict[str, Any] = {"at": 0.0, "counts": {}}
_live_lock = threading.Lock()


def live_counts(titles: Callable[[], Iterable[str]], wait: bool = True) -> dict[str, int]:
    """How many live ads carry each of our titles, word for word. One quick pass over the index every 30 minutes
    (word runs looked up in a set, never one scan per role: 8 full role scans took 2-3 s). wait=False never makes a
    reply wait: it returns the last counts ({} at first: buttons keep their usual order) and counts in the background."""
    if not wait:
        if (not _live["at"] or time.monotonic() - _live["at"] >= _LIVE_TTL_SECONDS) and not _live_lock.locked():
            threading.Thread(target=live_counts, args=(titles,), name="job-elf-live-counts", daemon=True).start()
        return _live["counts"]
    with _live_lock:
        if _live["at"] and time.monotonic() - _live["at"] < _LIVE_TTL_SECONDS:
            return _live["counts"]
        want = {r.lower() for r in all_titles()}
        longest = max(len(r.split()) for r in want)
        counts: dict[str, int] = {}
        for title in titles():
            ws = re.findall(r"[a-z0-9]+", str(title or "").lower())
            grams = {" ".join(ws[i:i + n]) for n in range(1, longest + 1) for i in range(len(ws) - n + 1)}
            for g in grams & want:
                counts[g] = counts.get(g, 0) + 1
        _live.update(at=time.monotonic(), counts=counts)
        return counts


def reset_live() -> None:
    with _live_lock:
        _live.update(at=0.0, counts={})
