"""Independent test data for the Job Elf agent eval: roles with their own title synonym map, places with their own
geographic truth, synthetic CVs. Nothing here imports product code (agent, matcher, places, ...), so the answer key
never moves when the product does.

ROLES: name -> (group, regex every shown title must match). The regex is the role family (the role, its synonyms and
same-family neighbours a reasonable person would accept). PLACES: kind-specific truth, checked against GeoNames
(data/geo/*.tsv) and the loc-truth labels, never against places.py.
"""
from __future__ import annotations

# --------------------------------------------------------------------------------------------------- roles
_R = [
    # care
    ("Care assistant", "care", r"care|carer|support worker|healthcare assistant|\bhca\b|support"),
    ("Support worker", "care", r"support worker|care|carer|support|enabler|key worker|healthcare assistant"),
    ("Home carer", "care", r"carer|care|support worker|domiciliary|home"),
    ("Healthcare assistant", "care", r"healthcare|health care|\bhca\b|care|nursing assistant|support worker|clinical support"),
    ("Residential care worker", "care", r"care|residential|support worker|carer|youth"),
    ("Social worker", "care", r"social work|case worker|caseworker|safeguarding|family support"),
    ("Counsellor", "care", r"counsel|therapist|psycholog|wellbeing|mental health|support"),
    # NHS / clinical
    ("Nurse", "nhs", r"nurs|midwi|\bhca\b|healthcare assistant|clinical|ward|matron|theatre|practitioner|sister|health ?care"),
    ("Mental health nurse", "nhs", r"mental health|nurs|psychiatr|\brmn\b|clinical|wellbeing"),
    ("Midwife", "nhs", r"midwi|maternity|nurs|obstetric"),
    ("Paramedic", "nhs", r"paramedic|ambulance|emergency|clinical|urgent care|practitioner"),
    ("Physiotherapist", "nhs", r"physio|therap|rehabilitation|musculoskeletal|\bmsk\b|clinical"),
    ("Occupational therapist", "nhs", r"occupational therap|therap|\bot\b|rehabilitation|clinical"),
    ("Pharmacist", "nhs", r"pharmac|medicines|dispens|clinical"),
    ("Radiographer", "nhs", r"radiograph|imaging|x-ray|sonograph|mri|\bct\b|ultrasound"),
    ("Doctor", "nhs", r"doctor|physician|\bgp\b|medical|consultant|registrar|clinical|surgeon|\bf[12]\b|resident|\bmd\b"),
    ("Dental nurse", "nhs", r"dental|nurs|dentist|hygien"),
    ("Medical receptionist", "nhs", r"reception|medical|patient|admin|front of house|practice"),
    # teaching
    ("Primary teacher", "teaching", r"teach|primary|class|\bks[12]\b|year [1-6]|educat|school"),
    ("Secondary teacher", "teaching", r"teach|secondary|\bks[345]\b|head of|educat|school|lecturer|instructor"),
    ("Teaching assistant", "teaching", r"teaching assistant|\bta\b|\bhlta\b|learning support|classroom|school|support|education"),
    ("Maths teacher", "teaching", r"math|teach|numeracy|educat|tutor"),
    ("Science teacher", "teaching", r"science|physics|chemistry|biology|teach|educat|tutor"),
    ("SEN teacher", "teaching", r"\bsen\b|special (?:educational )?needs|\bsend\b|teach|learning support|inclusion"),
    ("English teacher", "teaching", r"english|teach|literacy|educat|tutor|\besl\b|\btefl\b"),
    ("Lecturer", "teaching", r"lectur|professor|teach|academic|instructor|tutor|faculty|trainer|educat"),
    ("Nursery practitioner", "teaching", r"nursery|early years|childcare|practitioner|pre-?school|child"),
    ("Tutor", "teaching", r"tutor|teach|instructor|coach|educat|trainer"),
    # retail
    ("Retail assistant", "retail", r"retail|sales|shop|store|customer|cashier|assistant|colleague|team member|stock"),
    ("Sales assistant", "retail", r"sales|retail|shop|store|customer|assistant|advisor|adviser|team member"),
    ("Cashier", "retail", r"cashier|checkout|till|retail|store|customer|team member|sales"),
    ("Store manager", "retail", r"store|shop|retail|branch|manager|duty|supervisor"),
    ("Visual merchandiser", "retail", r"merchandis|visual|display|retail|store"),
    ("Shop assistant", "retail", r"shop|retail|sales|store|customer|assistant|team member|cashier"),
    # hospitality
    ("Chef", "hospitality", r"chef|cook|kitchen|sous|commis|\bcdp\b|culinary|catering"),
    ("Barista", "hospitality", r"barista|coffee|cafe|café|server|hospitality|team member|front of house"),
    ("Waiter", "hospitality", r"wait|server|front of house|restaurant|hospitality|service|team member|bar"),
    ("Bartender", "hospitality", r"bar ?(?:tender|staff|person|team)|bar|mixolog|hospitality|server|front of house"),
    ("Hotel receptionist", "hospitality", r"reception|front (?:of house|desk)|hotel|guest|concierge|hospitality"),
    ("Kitchen porter", "hospitality", r"kitchen|porter|catering|cleaner|steward|chef|food prep"),
    ("Housekeeper", "hospitality", r"housekeep|room attendant|cleaner|domestic|hotel|chamber|laundry"),
    ("Restaurant manager", "hospitality", r"restaurant|manager|front of house|hospitality|duty|general manager|supervisor|venue"),
    # trades
    ("Electrician", "trades", r"electric|\bm&e\b|wireman|installer|maintenance|technician|mechanical and electrical"),
    ("Plumber", "trades", r"plumb|heating|gas|pipe|maintenance|\bm&e\b|installer"),
    ("Carpenter", "trades", r"carpent|joiner|joinery|woodwork|fitter|maintenance|shopfit"),
    ("Welder", "trades", r"weld|fabricat|fitter|metal|boilermaker|steel"),
    ("Bricklayer", "trades", r"bricklay|brick|mason|construction|labourer|building|tradesperson"),
    ("Painter and decorator", "trades", r"paint|decorat|finisher|maintenance|plaster"),
    ("Mechanic", "trades", r"mechanic|technician|fitter|vehicle|service|engineer|auto|maintenance"),
    ("HVAC technician", "trades", r"hvac|air con|refrigerat|heating|ventilat|technician|cooling|engineer"),
    ("Gas engineer", "trades", r"gas|heating|boiler|plumb|engineer|installer|technician"),
    ("Joiner", "trades", r"joiner|carpent|joinery|woodwork|fitter"),
    # logistics
    ("Warehouse operative", "logistics", r"warehouse|operative|picker|packer|stock|logistic|distribution|inventory|goods|fulfil|forklift"),
    ("Delivery driver", "logistics", r"driver|delivery|courier|van|logistic|rider|transport"),
    ("HGV driver", "logistics", r"hgv|lgv|driver|class [12]|truck|lorry|transport|logistic"),
    ("Forklift driver", "logistics", r"forklift|fork lift|\bfltt?\b|reach|warehouse|driver|operative|logistic|material"),
    ("Logistics coordinator", "logistics", r"logistic|supply chain|transport|dispatch|coordinator|planner|shipping|freight|distribution"),
    ("Courier", "logistics", r"courier|driver|delivery|rider|logistic|van"),
    ("Picker packer", "logistics", r"pick|pack|warehouse|operative|fulfil|logistic|stock|distribution"),
    # office
    ("Administrator", "office", r"admin|office|clerk|coordinator|assistant|secretary|support|receptionist|officer"),
    ("Receptionist", "office", r"reception|front (?:of house|desk)|admin|office|front office|concierge|assistant"),
    ("Office manager", "office", r"office|admin|manager|facilities|operations|coordinator"),
    ("Personal assistant", "office", r"personal assistant|\bpa\b|executive assistant|\bea\b|secretar|admin|office"),
    ("Customer service advisor", "office", r"customer|service|advis|support|contact cent|client|helpdesk|call cent|care"),
    ("Data entry clerk", "office", r"data entry|clerk|admin|data|input|records|typist|processing|office"),
    ("HR assistant", "office", r"\bhr\b|human resources|people|talent|recruit|admin|payroll|resourc"),
    ("Recruitment consultant", "office", r"recruit|talent|resourc|consultant|staffing|sourc|headhunt"),
    ("Project coordinator", "office", r"project|coordinator|programme|delivery|pmo|planner|admin"),
    ("Executive assistant", "office", r"executive assistant|\bea\b|personal assistant|\bpa\b|secretar|admin|office"),
    # tech
    ("Software engineer", "tech", r"software|engineer|developer|programmer|\bswe\b|full[- ]?stack|back[- ]?end|front[- ]?end|\bsde\b|coder"),
    ("Frontend developer", "tech", r"front[- ]?end|web|\bui\b|react|angular|vue|javascript|typescript|software|developer|engineer"),
    ("Backend engineer", "tech", r"back[- ]?end|software|engineer|developer|platform|\bapi\b|server|java|python|\bgo\b|node"),
    ("DevOps engineer", "tech", r"devops|dev ops|\bsre\b|site reliability|platform|infrastructure|cloud|engineer|release|build|automation"),
    ("QA engineer", "tech", r"\bqa\b|quality|test|sdet|automation|tester"),
    ("Mobile developer", "tech", r"mobile|ios|android|flutter|react native|app developer|swift|kotlin|software|developer"),
    ("Security engineer", "tech", r"secur|cyber|infosec|penetration|soc analyst|appsec|\bgrc\b|threat|engineer"),
    ("Cloud engineer", "tech", r"cloud|aws|azure|gcp|infrastructure|platform|devops|\bsre\b|engineer|solutions"),
    ("IT support", "tech", r"\bit\b|support|helpdesk|help desk|desktop|service desk|technician|technical|systems|infrastructure"),
    ("Systems administrator", "tech", r"system|sysadmin|administrator|infrastructure|\bit\b|network|linux|windows|support|devops"),
    ("Network engineer", "tech", r"network|infrastructure|cisco|telecom|wireless|systems|engineer|\bit\b"),
    ("Solutions architect", "tech", r"architect|solutions|cloud|technical|engineer|pre-?sales|consultant"),
    ("Full stack developer", "tech", r"full[- ]?stack|software|developer|engineer|web|front[- ]?end|back[- ]?end"),
    # data
    ("Data analyst", "data", r"data|analyst|analytics|insight|\bbi\b|business intelligence|reporting|intelligence|\bmi\b"),
    ("Data scientist", "data", r"data|scien|machine learning|\bml\b|\bai\b|analytics|statistic|quant|research|nlp|applied"),
    ("Data engineer", "data", r"data|engineer|etl|pipeline|analytics|platform|warehouse|spark|\bbi\b|database"),
    ("BI analyst", "data", r"\bbi\b|business intelligence|analyst|analytics|data|insight|reporting|power ?bi|tableau|intelligence"),
    ("Machine learning engineer", "data", r"machine learning|\bml\b|\bai\b|data scien|deep learning|nlp|research|applied|engineer|mlops|llm"),
    ("Analytics engineer", "data", r"analytics|data|dbt|engineer|\bbi\b|analyst|insight"),
    # design
    ("Graphic designer", "design", r"graphic|designer|design|artwork|visual|creative|illustrat|brand|studio|layout|dtp"),
    ("UX designer", "design", r"\bux\b|user experience|product design|\bui\b|interaction|designer|research|design"),
    ("Product designer", "design", r"product design|\bux\b|\bui\b|designer|design|interaction|visual"),
    ("UI designer", "design", r"\bui\b|user interface|visual|designer|design|product design|\bux\b|interface"),
    ("Interior designer", "design", r"interior|design|space plan|furnish|architect|fit[- ]?out|visuali[sz]er"),
    ("Video editor", "design", r"video|editor|motion|animat|post[- ]production|content|producer|film|creative|media"),
    ("Illustrator", "design", r"illustrat|artist|designer|design|animat|artwork|visual|creative|concept"),
    # marketing
    ("Marketing manager", "marketing", r"market|brand|growth|campaign|communications|demand gen|digital|content|acquisition"),
    ("Digital marketing executive", "marketing", r"digital|market|\bppc\b|\bseo\b|social|content|performance|growth|campaign|e-?commerce|paid"),
    ("SEO specialist", "marketing", r"\bseo\b|search|organic|digital|content|market|growth"),
    ("Content writer", "marketing", r"content|writer|copy|editor|editorial|communications|journalist|author|market|social"),
    ("Social media manager", "marketing", r"social|community|content|digital|market|influencer|brand|communications"),
    ("Copywriter", "marketing", r"copy|writer|content|creative|editor|communications|brand|market"),
    ("PR officer", "marketing", r"\bpr\b|public relations|communications|press|media|publicist|comms|corporate affairs|reputation"),
    ("Brand manager", "marketing", r"brand|market|product|communications|category|growth|campaign"),
    ("Marketing executive", "marketing", r"market|campaign|digital|brand|content|communications|growth|events|social|executive|coordinator"),
    # finance
    ("Accountant", "finance", r"account|finance|financial|bookkeep|audit|\bacca\b|\bcima\b|\bicaew\b|controller|tax|payroll|ledger"),
    ("Financial analyst", "finance", r"financ|analyst|fp&a|investment|\bfpa\b|planning|accountant|forecast|treasury|risk"),
    ("Bookkeeper", "finance", r"bookkeep|account|finance|ledger|payroll|clerk|purchase|accounts|credit control"),
    ("Auditor", "finance", r"audit|assurance|risk|accountant|compliance|controls|finance"),
    ("Payroll administrator", "finance", r"payroll|pay |salary|benefits|\bhr\b|admin|finance|compensation"),
    ("Tax advisor", "finance", r"tax|account|advis|vat|finance|consult|compliance"),
    ("Credit controller", "finance", r"credit|collection|accounts receivable|finance|account|ledger|debt"),
    ("Investment analyst", "finance", r"invest|analyst|equity|portfolio|asset|fund|research|finance|credit|financial|capital|wealth|private"),
    # legal
    ("Solicitor", "legal", r"solicitor|lawyer|legal|counsel|attorney|associate|conveyanc|litigat|law"),
    ("Paralegal", "legal", r"paralegal|legal|law|conveyanc|solicitor|litigat|fee earner|assistant|clerk"),
    ("Legal secretary", "legal", r"legal|secretar|law|paralegal|admin|assistant|solicitor|pa\b"),
    ("Compliance officer", "legal", r"compliance|regulat|\baml\b|risk|legal|governance|\bkyc\b|audit|financial crime"),
    ("Lawyer", "legal", r"lawyer|solicitor|attorney|counsel|legal|law|barrister|associate|litigat"),
    ("Legal assistant", "legal", r"legal|paralegal|law|assistant|secretar|solicitor|conveyanc|clerk|admin"),
    # business / management
    ("Product manager", "business", r"product|\bpm\b|owner|programme|roadmap"),
    ("Project manager", "business", r"project|programme|delivery|\bpmo\b|scrum|agile|manager|change|coordinator"),
    ("Business analyst", "business", r"business|analyst|requirements|process|systems|\bba\b|analysis|change|data"),
    ("Sales executive", "business", r"sales|business development|\bbdr\b|\bsdr\b|account (?:executive|manager)|executive|commercial|\bbdm\b|revenue"),
    ("Account manager", "business", r"account|client|customer success|relationship|sales|commercial|partner"),
    ("Operations manager", "business", r"operation|manager|\bops\b|logistic|supply|site|facilities|delivery|production"),
    ("Customer success manager", "business", r"customer success|\bcsm\b|account|client|customer|onboarding|support|success|relationship"),
    # engineering / built env
    ("Mechanical engineer", "engineering", r"mechanical|engineer|design|manufactur|maintenance|process|product|technician"),
    ("Civil engineer", "engineering", r"civil|engineer|structur|infrastructure|geotech|highway|construction|site|drainage|water"),
    ("Electrical engineer", "engineering", r"electric|engineer|power|control|systems|instrument|\bm&e\b|automation|design"),
    ("Architect", "engineering", r"architect|design|technologist|building|urban|planner|bim"),
    ("Quantity surveyor", "engineering", r"surveyor|quantity|\bqs\b|cost|commercial|estimat|construction|contracts"),
    ("Site manager", "engineering", r"site|construction|manager|project|foreman|supervisor|contracts|build|engineer"),
    # grad / entry
    ("Graduate analyst", "grad", r"graduate|analyst|trainee|junior|associate|entry|early careers|scheme|programme|intern"),
    ("Intern", "grad", r"intern|placement|trainee|graduate|apprentice|student|junior|work experience|early careers"),
    ("Apprentice", "grad", r"apprentic|trainee|trainee|intern|junior|entry|graduate|earn|learner"),
    ("Management trainee", "grad", r"trainee|graduate|management|scheme|programme|junior|early careers|assistant manager|intern"),
    ("Junior developer", "grad", r"junior|developer|engineer|software|graduate|trainee|associate|entry|programmer|web"),
    # misc
    ("Security guard", "misc", r"secur|guard|door|steward|patrol|officer|\bsia\b|concierge|cctv|protection"),
    ("Cleaner", "misc", r"clean|housekeep|domestic|janitor|hygien|caretaker|porter|maintenance"),
    ("Librarian", "misc", r"librar|archiv|information|records|knowledge|collections|learning resource"),
    ("Researcher", "misc", r"research|scientist|analyst|investigator|associate|fellow|postdoc|insight|academic"),
    ("Veterinary nurse", "misc", r"vet|animal|nurs|veterinary|clinical|practice"),
    ("Personal trainer", "misc", r"personal train|fitness|gym|coach|instructor|health|wellbeing|sport|leisure"),
    ("Receptionist (dental)", "misc", r"reception|dental|admin|front|patient|practice|coordinator"),
]
# Tightened families: a bare "engineer", "assistant", "manager", "support" or "design" in a title is not enough to be the role.
_TIGHT = {
    "Retail assistant": r"retail|sales (?:assistant|advis|associate)|shop|store|cashier|colleague|customer (?:assistant|advis)|"
                        r"shop floor|team member",
    "Care assistant": r"\bcare\b|carer|support worker|healthcare assistant|\bhca\b|care assistant",
    "Support worker": r"support worker|\bcare\b|carer|enabler|key worker|healthcare assistant|support assistant|community support",
    "Sales assistant": r"sales|retail|shop|store|customer (?:assistant|advis)|team member",
    "Mechanic": r"mechanic|vehicle|automotive|motor|garage|fitter|technician|\bmot\b|fleet",
    "Software engineer": r"software|developer|programmer|\bswe\b|\bsde\b|full[- ]?stack|back[- ]?end|front[- ]?end|coder|"
                         r"(?:platform|application|cloud|systems|web|mobile|java|python|net|devops|ml|ai|data|infrastructure|"
                         r"embedded|firmware|c\+\+)\s+engineer",
    "Frontend developer": r"front[- ]?end|web|\bui\b|react|angular|vue|javascript|typescript|software developer|software engineer",
    "Backend engineer": r"back[- ]?end|\bapi\b|server|platform|software|java|python|node|golang|\.net|services",
    "Full stack developer": r"full[- ]?stack|software (?:developer|engineer)|web developer|front[- ]?end|back[- ]?end",
    "DevOps engineer": r"devops|dev ops|\bsre\b|site reliability|platform|infrastructure|cloud|release|build|automation|\bci/cd\b",
    "Security engineer": r"secur|cyber|infosec|penetration|soc analyst|appsec|\bgrc\b|threat",
    "Cloud engineer": r"cloud|aws|azure|gcp|infrastructure|platform|devops|\bsre\b|solutions architect",
    "Data engineer": r"data|etl|pipeline|warehouse|spark|database|analytics engineer|\bbi\b",
    "Analytics engineer": r"analytics|data|dbt|\bbi\b|insight",
    "Administrator": r"admin|office|clerk|coordinator|secretar|receptionist|business support",
    "Marketing executive": r"market|campaign|digital|brand|content|communications|growth|events|social",
    "Mechanical engineer": r"mechanical|manufactur|plant|\bcad\b|hvac|maintenance engineer|design engineer|process engineer",
    "Civil engineer": r"civil|structur|geotech|highway|drainage|infrastructure|site engineer|construction|water engineer",
    "Electrical engineer": r"electric|power|instrument|\bm&e\b|control|substation|protection|automation",
    "Operations manager": r"operation|\bops\b|site manager|general manager|production|facilities|supply chain|logistics manager|warehouse manager",
    "Project manager": r"project|programme|delivery|\bpmo\b|scrum|agile",
    "Store manager": r"store|shop|retail|branch|boutique|duty manager",
    "Restaurant manager": r"restaurant|front of house|hospitality|venue|general manager|bar manager|\bpub\b|duty manager",
    "Nurse": r"nurs|midwi|\bhca\b|healthcare assistant|matron|theatre|sister|health care assistant",
    "Doctor": r"doctor|physician|\bgp\b|medical|consultant|registrar|surgeon|\bf[12]\b|\bmd\b|\bsho\b",
    "Physiotherapist": r"physio|musculoskeletal|\bmsk\b|rehabilitation|therapist",
    "Primary teacher": r"teach|primary|\bks[12]\b|year [1-6]|classroom|educat",
    "Secondary teacher": r"teach|secondary|\bks[345]\b|head of|educat|lecturer|instructor",
    "Teaching assistant": r"teaching assistant|\bta\b|\bhlta\b|learning support|classroom|school support|education support|\bsen\b",
    "IT support": r"\bit\b|helpdesk|help desk|desktop|service desk|technician|technical support|systems|infrastructure|support analyst",
    "Systems administrator": r"system|sysadmin|administrator|infrastructure|\bit\b|network|linux|windows|devops",
    "Customer service advisor": r"customer|advis|contact cent|client|helpdesk|call cent|service advisor|care team",
    "Personal assistant": r"personal assistant|\bpa\b|executive assistant|\bea\b|secretar|office support",
    "Researcher": r"research|scientist|investigator|fellow|postdoc|insight|academic",
}
_R = [(n, g, _TIGHT.get(n, rx)) for n, g, rx in _R]
ROLES = {n: {"role": n, "group": g, "family": rx} for n, g, rx in _R}
ROLE_NAMES = [n for n, _, _ in _R]

# roles that make sense with an entry-level / grad framing, used for grad scenarios
GRAD_ROLES = ["Graduate analyst", "Intern", "Apprentice", "Management trainee", "Junior developer", "Data analyst",
              "Marketing executive", "Accountant", "Software engineer", "Teaching assistant", "Paralegal",
              "Financial analyst", "Graphic designer", "Content writer", "Business analyst", "HR assistant",
              "Researcher", "Sales executive", "Project coordinator", "Social media manager"]
# a different-field role to use in career-change sentences ("I used to be a X")
CHANGE_FROM = ["teacher", "nurse", "chef", "barista", "retail manager", "accountant", "bartender", "driver", "waiter",
               "receptionist", "teaching assistant", "sales assistant", "carer", "warehouse operative"]

# --------------------------------------------------------------------------------------------------- places
# kind: city (name, iso, admin1 GeoNames code or None) | region (admin1 for iso; code) | county (outcode county regex)
#       nation (UK nations) | country | continent | remote | postcode | ambig (alts = list of valid readings)
# `say` is what the user types, `echo` words any of which the reply must contain (lowercase, accent-folded).
def _c(say, name, iso, a1=None, echo=None, cat="city"):
    return dict(say=say, kind="city", name=name, iso=iso, admin1=a1, echo=echo or [name.lower()], cat=cat)


PLACES: list[dict] = []
_uk_cities = [("London", "ENG"), ("Manchester", "ENG"), ("Birmingham", "ENG"), ("Leeds", "ENG"), ("Glasgow", "SCT"),
              ("Edinburgh", "SCT"), ("Liverpool", "ENG"), ("Bristol", "ENG"), ("Sheffield", "ENG"),
              ("Newcastle", "ENG"), ("Cardiff", "WLS"), ("Belfast", "NIR"), ("Nottingham", "ENG"), ("Leicester", "ENG"),
              ("Southampton", "ENG"), ("Oxford", "ENG"), ("Cambridge", "ENG"), ("Brighton", "ENG"), ("York", "ENG"),
              ("Aberdeen", "SCT"), ("Norwich", "ENG"), ("Exeter", "ENG"), ("Plymouth", "ENG"), ("Swansea", "WLS"),
              ("Coventry", "ENG"), ("Reading", "ENG"), ("Milton Keynes", "ENG"), ("Derby", "ENG"), ("Dundee", "SCT"),
              ("Portsmouth", "ENG")]
for n, a in _uk_cities:
    PLACES.append(_c(n, n, "GB", a, cat="uk_city"))
for n, a in [("Aberystwyth", "WLS"), ("Llanelli", "WLS"), ("Croydon", "ENG"), ("Slough", "ENG"), ("Guildford", "ENG"),
             ("Harrogate", "ENG"), ("Bath", "ENG"), ("Chester", "ENG"), ("Lancaster", "ENG"), ("Stirling", "SCT"),
             ("Inverness", "SCT"), ("Darlington", "ENG"), ("Ipswich", "ENG"), ("Wrexham", "WLS"), ("Luton", "ENG"),
             ("Bournemouth", "ENG"), ("Cheltenham", "ENG"), ("Doncaster", "ENG"), ("Stockport", "ENG"), ("Swindon", "ENG"),
             ("Lisburn", "NIR"), ("Colchester", "ENG"), ("Worcester", "ENG"), ("Durham", "ENG"), ("Carlisle", "ENG")]:
    PLACES.append(_c(n, n, "GB", a, cat="uk_town"))
PLACES.append(dict(say="Perth, Scotland", kind="city", name="Perth", iso="GB", admin1="SCT", echo=["perth"], cat="uk_town"))
PLACES.append(dict(say="Newport, Wales", kind="city", name="Newport", iso="GB", admin1="WLS", echo=["newport"], cat="uk_town"))
for n, code in [("England", "ENG"), ("Scotland", "SCT"), ("Wales", "WLS"), ("Northern Ireland", "NIR")]:
    PLACES.append(dict(say=n, kind="region", iso="GB", admin1=code, name=n, echo=[n.lower()], cat="uk_nation"))
for n, rx in [("Kent", r"^kent$"), ("Yorkshire", r"yorkshire"), ("Devon", r"^devon$"), ("Essex", r"^essex$"),
              ("Surrey", r"^surrey$"), ("Lancashire", r"lancashire"), ("Cornwall", r"^cornwall$"),
              ("West Yorkshire", r"west yorkshire"), ("Greater Manchester", r"greater manchester"),
              ("Norfolk", r"^norfolk$"), ("Hampshire", r"^hampshire$"), ("Cumbria", r"^cumbria$")]:
    PLACES.append(dict(say=n, kind="county", iso="GB", county_re=rx, name=n, echo=[n.lower()], cat="uk_county"))
PLACES.append(dict(say="the UK", kind="country", iso="GB", name="United Kingdom", echo=["uk", "united kingdom", "britain"], cat="uk_country"))
PLACES.append(dict(say="United Kingdom", kind="country", iso="GB", name="United Kingdom", echo=["uk", "united kingdom", "britain"], cat="uk_country"))
for n, a, echo in [("New York", "NY", ["new york", "nyc"]), ("San Francisco", "CA", ["san francisco"]), ("Seattle", "WA", None),
                   ("Austin", "TX", None), ("Boston", "MA", None), ("Chicago", "IL", None), ("Los Angeles", "CA", ["los angeles"]),
                   ("Denver", "CO", None), ("Atlanta", "GA", None), ("Miami", "FL", None), ("Pittsburgh", "PA", None),
                   ("Phoenix", "AZ", None), ("Dallas", "TX", None), ("Houston", "TX", None), ("San Diego", "CA", ["san diego"]),
                   ("Minneapolis", "MN", None), ("Nashville", "TN", None), ("Philadelphia", "PA", None),
                   ("San Jose", "CA", ["san jose"]), ("Raleigh", "NC", None), ("Salt Lake City", "UT", ["salt lake"]),
                   ("Detroit", "MI", None), ("Columbus", "OH", None), ("Charlotte", "NC", None), ("Las Vegas", "NV", ["las vegas"])]:
    PLACES.append(_c(n, n, "US", a, echo=echo, cat="us_city"))
PLACES.append(dict(say="Washington DC", kind="city", name="Washington", iso="US", admin1="DC", echo=["washington"], cat="us_city"))
PLACES.append(dict(say="St. Louis", kind="city", name="St. Louis", iso="US", admin1="MO", echo=["st. louis", "st louis", "saint louis"], cat="us_city"))
PLACES.append(dict(say="Portland, Oregon", kind="city", name="Portland", iso="US", admin1="OR", echo=["portland"], cat="us_city"))
PLACES.append(dict(say="Cambridge, MA", kind="city", name="Cambridge", iso="US", admin1="MA", echo=["cambridge"], cat="us_city"))
PLACES.append(dict(say="Birmingham, AL", kind="city", name="Birmingham", iso="US", admin1="AL", echo=["birmingham"], cat="us_city"))
PLACES.append(dict(say="London, Ontario", kind="city", name="London", iso="CA", admin1="08", echo=["london"], cat="ca_city"))
for n, c, echo in [("Texas", "TX", None), ("California", "CA", None), ("Florida", "FL", None), ("Ohio", "OH", None),
                   ("Colorado", "CO", None), ("Massachusetts", "MA", None), ("Illinois", "IL", None),
                   ("New York State", "NY", ["new york"]), ("Washington state", "WA", ["washington"]), ("Georgia, USA", "GA", ["georgia"]),
                   ("Pennsylvania", "PA", None), ("North Carolina", "NC", ["north carolina"])]:
    PLACES.append(dict(say=n, kind="region", iso="US", admin1=c, name=n, echo=echo or [n.lower()], cat="us_state"))
for n, iso, echo in [("Berlin", "DE", None), ("Munich", "DE", ["munich", "münchen", "munchen"]), ("Amsterdam", "NL", None),
                     ("Paris", "FR", None), ("Dublin", "IE", None), ("Madrid", "ES", None), ("Barcelona", "ES", None),
                     ("Lisbon", "PT", None), ("Stockholm", "SE", None), ("Zurich", "CH", ["zurich", "zürich"]),
                     ("Toronto", "CA", None), ("Vancouver", "CA", None), ("Montreal", "CA", ["montreal", "montréal"]),
                     ("Sydney", "AU", None), ("Melbourne", "AU", None), ("Singapore", "SG", None),
                     ("Bangalore", "IN", ["bangalore", "bengaluru"]), ("Mumbai", "IN", None), ("Tokyo", "JP", None),
                     ("Dubai", "AE", None), ("Tel Aviv", "IL", ["tel aviv"]), ("Cape Town", "ZA", ["cape town"]),
                     ("Warsaw", "PL", None), ("Copenhagen", "DK", None), ("Vienna", "AT", ["vienna", "wien"]),
                     ("Milan", "IT", ["milan", "milano"]), ("Hamburg", "DE", None), ("Brussels", "BE", None),
                     ("Auckland", "NZ", None), ("Sao Paulo", "BR", ["sao paulo", "são paulo"]), ("Hong Kong", "HK", ["hong kong"]),
                     ("Seoul", "KR", None), ("Mexico City", "MX", ["mexico city"]), ("Nairobi", "KE", None), ("Lagos", "NG", None)]:
    PLACES.append(_c(n, n, iso, None, echo=echo, cat="world_city"))
for n, iso, echo in [("Germany", "DE", None), ("France", "FR", None), ("Ireland", "IE", None), ("Canada", "CA", None),
                     ("Australia", "AU", None), ("India", "IN", None), ("the Netherlands", "NL", ["netherlands", "dutch"]),
                     ("Spain", "ES", None), ("Poland", "PL", None), ("Singapore", "SG", None), ("Japan", "JP", None),
                     ("Brazil", "BR", None), ("UAE", "AE", ["uae", "united arab emirates", "dubai"]), ("Switzerland", "CH", None),
                     ("Sweden", "SE", None), ("New Zealand", "NZ", ["new zealand"]), ("the US", "US", ["us", "usa", "united states", "america"]),
                     ("USA", "US", ["us", "usa", "united states", "america"]), ("Portugal", "PT", None), ("South Africa", "ZA", ["south africa"])]:
    PLACES.append(dict(say=n, kind="country", iso=iso, name=n, echo=echo or [n.lower()], cat="country"))
for n, cont, echo in [("Europe", "EU", ["europe", "european", "eu"]), ("Asia", "AS", ["asia", "asian"]),
                      ("North America", "NA", ["north america", "usa", "canada", "us"]), ("Africa", "AF", ["africa", "african"]),
                      ("South America", "SA", ["south america", "latin america", "latam"]), ("Oceania", "OC", ["oceania", "australia", "pacific"])]:
    PLACES.append(dict(say=n, kind="continent", cont=cont, name=n, echo=echo, cat="continent"))
for n, iso, echo in [("remote", None, ["remote"]), ("remote UK", "GB", ["remote", "uk"]), ("remote US", "US", ["remote", "us", "usa", "united states"]),
                     ("remote", None, ["remote"]), ("anywhere", None, ["remote", "anywhere"]), ("remote Europe", "EU", ["remote", "europe"]),
                     ("remote Canada", "CA", ["remote", "canada"]), ("remote in the UK", "GB", ["remote", "uk"]),
                     ("work from home", None, ["remote", "home"]), ("remote USA", "US", ["remote", "us", "usa", "united states"])]:
    PLACES.append(dict(say=n, kind="remote", iso=iso, name=n, echo=echo, cat="remote"))
for n, out, iso, echo in [("M1 1AE", "M1", "GB", ["m1", "manchester"]), ("LS1 4AP", "LS1", "GB", ["ls1", "leeds"]),
                          ("SW1A 1AA", "SW1A", "GB", ["sw1a", "london", "westminster"]), ("EC1A 1BB", "EC1A", "GB", ["ec1a", "london"]),
                          ("B1 1BB", "B1", "GB", ["b1", "birmingham"]), ("G1 1XQ", "G1", "GB", ["g1", "glasgow"]),
                          ("BS1 4DJ", "BS1", "GB", ["bs1", "bristol"]), ("EH1 1YZ", "EH1", "GB", ["eh1", "edinburgh"]),
                          ("CF10 1AA", "CF10", "GB", ["cf10", "cardiff"]), ("NE1 4ST", "NE1", "GB", ["ne1", "newcastle"]),
                          ("L1 8JQ", "L1", "GB", ["l1", "liverpool"]), ("S1 2HE", "S1", "GB", ["s1", "sheffield"])]:
    PLACES.append(dict(say=n, kind="postcode", outcode=out, iso=iso, name=n, echo=echo, cat="postcode"))
for n, city, a1, echo in [("10001", "New York", "NY", ["10001", "new york"]), ("94103", "San Francisco", "CA", ["94103", "san francisco"]),
                          ("98101", "Seattle", "WA", ["98101", "seattle"]), ("60601", "Chicago", "IL", ["60601", "chicago"]),
                          ("78701", "Austin", "TX", ["78701", "austin"])]:
    PLACES.append(dict(say=n, kind="city", name=city, iso="US", admin1=a1, echo=echo, cat="postcode"))
# ambiguous names: any reading is right, as is asking which one. alts are (name, iso, admin1)
_AMB = [("Portland", [("Portland", "US", "OR"), ("Portland", "US", "ME"), ("Portland", "GB", None)]),
        ("Perth", [("Perth", "AU", "08"), ("Perth", "GB", "SCT")]),
        ("Newport", [("Newport", "GB", "WLS"), ("Newport", "GB", "ENG"), ("Newport", "US", None)]),
        ("Richmond", [("Richmond", "GB", "ENG"), ("Richmond", "US", "VA"), ("Richmond", "CA", "02")]),
        ("Cambridge", [("Cambridge", "GB", "ENG"), ("Cambridge", "US", "MA"), ("Cambridge", "CA", "08")]),
        ("Birmingham", [("Birmingham", "GB", "ENG"), ("Birmingham", "US", "AL")]),
        ("Springfield", [("Springfield", "US", None)]),
        ("Columbia", [("Columbia", "US", None)]),
        ("Georgia", [dict(kind="region", iso="US", admin1="GA"), dict(kind="country", iso="GE")]),
        ("Dublin", [("Dublin", "IE", None), ("Dublin", "US", "OH"), ("Dublin", "US", "CA")]),
        ("London", [("London", "GB", "ENG"), ("London", "CA", "08")]),
        ("Boston", [("Boston", "US", "MA"), ("Boston", "GB", "ENG")]),
        ("Kent", [dict(kind="county", iso="GB", county_re=r"^kent$"), ("Kent", "US", "WA")]),
        ("Bristol", [("Bristol", "GB", "ENG"), ("Bristol", "US", None)]),
        ("Manchester", [("Manchester", "GB", "ENG"), ("Manchester", "US", None)]),
        ("Hamilton", [("Hamilton", "CA", "08"), ("Hamilton", "GB", "SCT"), ("Hamilton", "NZ", None)]),
        ("Cambridge MA", [("Cambridge", "US", "MA")]), ("Birmingham Alabama", [("Birmingham", "US", "AL")]),
        ("London Ontario", [("London", "CA", "08")])]
for n, alts in _AMB:
    alts = [a if isinstance(a, dict) else (a[0], a[1], a[2]) for a in alts]
    PLACES.append(dict(say=n, kind="ambig", alts=[a if isinstance(a, dict) else dict(name=a[0], iso=a[1], admin1=a[2]) for a in alts], name=n,
                       echo=[n.lower().split()[0]], cat="ambiguous"))
for i, p in enumerate(PLACES):
    p["key"] = f"pl{i:03d}"

# category mix (per 100 scenarios): which place category each scenario slot draws from
CAT_MIX = {"uk_city": 24, "uk_town": 7, "uk_nation": 3, "uk_county": 3, "uk_country": 2, "us_city": 13, "us_state": 5,
           "ca_city": 1, "world_city": 11, "country": 6, "continent": 2, "remote": 6, "postcode": 5, "ambiguous": 12}
assert sum(CAT_MIX.values()) == 100

# --------------------------------------------------------------------------------------------------- CVs (synthetic)
_CV_BODY = {
    "tech": ("Software engineer with 4 years' experience building web services. Skills: Python, JavaScript, SQL, Docker, "
             "AWS, Git. Built an internal API used by 12 teams and cut deploy time by 40%. BSc Computer Science."),
    "data": ("Data analyst with 3 years' experience turning messy data into decisions. Skills: SQL, Python, Excel, Tableau, "
             "Power BI, statistics. Built weekly dashboards for sales leaders. BSc Mathematics."),
    "care": ("Compassionate support worker with 5 years' experience in residential care. Skills: personal care, medication "
             "support, safeguarding, care planning, first aid. NVQ Level 3 in Health and Social Care."),
    "service": ("Friendly customer-facing professional with 4 years in retail and hospitality. Skills: customer service, "
                "cash handling, stock control, team leadership, food hygiene. Employee of the month twice."),
    "office": ("Organised administrator with 5 years' experience supporting senior teams. Skills: Excel, Word, diary management, "
               "minute taking, invoicing, Sage. Reduced backlog by 30%."),
    "grad": ("Recent graduate (2:1, BA Business) seeking my first role. Placement year at a retail bank. Skills: Excel, "
             "presentations, research, teamwork, social media. Society treasurer for two years."),
}
_CV_BY_GROUP = {"tech": "tech", "data": "data", "care": "care", "nhs": "care", "teaching": "office", "retail": "service",
                "hospitality": "service", "trades": "service", "logistics": "service", "office": "office", "design": "grad",
                "marketing": "grad", "finance": "office", "legal": "office", "business": "office", "engineering": "tech",
                "grad": "grad", "misc": "service"}


def cv_for(group: str) -> str:
    return "Here is my CV:\nAlex Example (synthetic test profile)\n" + _CV_BODY[_CV_BY_GROUP.get(group, "grad")]


# --------------------------------------------------------------------------------------------------- strict role rules
# The family regex above is deliberately generous (one shared word is enough). These rules sit on top of it and are
# independent of the product's matcher. A shown title must pass its family regex AND:
#   require: match this (the role's head noun or qualifier, e.g. an SEN teacher title must say SEN / special needs)
#   deny:    must not match this (a different job that shares a generic word: "management", "operations", "architect")
# plus two global rules in check_role: a Recruiter/talent-acquisition listing never answers a non-recruiter ask, and an
# on-site role (retail, hospitality) shown as remote fails unless the user asked for remote.
_ESL = r"\besl\b|\btefl\b|\btesol\b|online english|online esl|online (?:teacher|tutor)|private lessons|conversation (?:tutor|teacher)"
_NPPA = r"nurse practitioner|physician(?:'?s)? assistant"
_IT_ARCH = (r"(?:solutions?|software|cloud|enterprise|data|soc|chip|mcu|asic|network|security|technical|systems?|services?|platform|"
            r"infrastructure|it|digital|application|information|ai|ml|integration|database|devops|fpga|hardware|automotive|"
            r"principal|staff)\s+(?:\w+\s+)?architect|architect\s*\((?:it|software|cloud)")
ROLE_RULES = {
    "Management trainee": {"require": (r"management (?:trainee|graduate|programme|program|scheme)|manager (?:trainee|in training)|"
                                       r"trainee (?:\w+ ){0,2}manag|graduate (?:\w+ ){0,2}manag|(?:assistant|deputy|junior|duty|shift) "
                                       r"(?:\w+ )?manager|leadership (?:programme|program|trainee|development)|future leaders?|"
                                       r"early careers? (?:\w+ )?manag|management apprentice")},
    "Architect": {"require": r"architect|technologist|\bbim\b|urban design", "deny": _IT_ARCH},
    "SEN teacher": {"require": (r"\bsen\b|\bsend\b|special (?:educational )?needs|additional (?:learning|support) needs|\baln\b|autis|"
                                r"\basd\b|inclusion|learning support|sensory|behaviour|complex needs|specialist (?:teacher|provision)|"
                                r"\bsenco\b|\bsencos\b|resource(?:d)? provision"),
                    "deny": _ESL},
    "Primary teacher": {"deny": r"secondary|\bks[345]\b|sixth form|high school|\bteacher of\b|subject teacher|head of|" + _ESL},
    "Secondary teacher": {"deny": r"primary school|eyfs|\bks[12]\b|elementary|nursery|" + _ESL},
    "Maths teacher": {"require": r"math|numeracy|statistic", "deny": _ESL},
    "Science teacher": {"require": r"science|physics|chemistry|biology", "deny": _ESL},
    "Teaching assistant": {"deny": r"operations|acquisition|recruit|" + _ESL},
    "Nursery practitioner": {"deny": _NPPA + "|" + _ESL},
    "Tutor": {"deny": r"clinical|nurs|midwif"},
    "Care assistant": {"deny": _NPPA}, "Healthcare assistant": {"deny": _NPPA}, "Home carer": {"deny": _NPPA},
    "Support worker": {"deny": _NPPA + r"|biomedical|laborator|\blab\b|germ cell|technical support|it support"},
    "Mental health nurse": {"require": r"mental|psychiat|\brmn\b|camhs|behavio|wellbeing", "deny": _NPPA},
    "Researcher": {"deny": r"nurse|nursing|operations|\bops\b|midwi"},
    "Financial analyst": {"deny": r"crime|compliance|\baml\b|\bkyc\b|fraud|sanction"},
    "Cloud engineer": {"deny": r"atlassian|jira|confluence|salesforce|servicenow|sharepoint|workday|\bsap\b|zendesk|okta"},
    "Digital marketing executive": {"deny": r"sales (?:executive|rep|development)|business development|\bsdr\b|account executive"},
    "Marketing executive": {"deny": r"sales (?:executive|rep|development)|business development|\bsdr\b|account executive"},
    "Operations manager": {"deny": r"people operations|hr operations|\bhr\b|talent|\bai trainer\b|trainer"},
    "Product manager": {"deny": r"operations|marketing"},
    "Account manager": {"deny": r"account[- ]based|\babm\b"},
    "Plumber": {"deny": r"inspector|surveyor|estimator|officer"},
    "Waiter": {"deny": r"waiting (?:list|time)|co-?ordinator"},
    "Chef": {"deny": r"\bhelper\b"},
    "Doctor": {"deny": r"recruit"},
    "English teacher": {"require": r"english|literacy|\bela\b|esol|language arts|\bmfl\b"},
    "Graduate analyst": {"deny": r"laborator|\blab\b"},
    "Data engineer": {"deny": r"data cent(?:er|re)"},
    "UI designer": {"deny": r"tutor|lessons"},
    "Social worker": {"deny": r"link worker|support worker|social prescrib"},
}
_DEV_NOT = (r"content (?:developer|engineer)|e-?learning|developer relations|devrel|business developer|property developer|"
            r"sales developer|business development|\bsdr\b|technical writer")
for _n in ("Junior developer", "Software engineer", "Frontend developer", "Backend engineer", "Full stack developer"):
    ROLE_RULES.setdefault(_n, {})["deny"] = _DEV_NOT
ONSITE_GROUPS = {"retail", "hospitality"}
ONSITE_TITLE_RE = (r"sales associate|sales assistant|retail|\bstore\b|\bshop\b|cashier|merchandis|barista|waiter|chef|\bcook\b|kitchen|"
                   r"bartender|housekeep")
RECRUITER_ROLES = {"Recruitment consultant"}
RECRUITER_TITLE_RE = r"\brecruit(?:er|ers|ing|ment)\b|talent acquisition|\bsourcer\b|headhunter"

# Recruiter rows: the desk part of "Agency · Desk, town" must name the role's field. Only roles where a neighbouring desk
# is a wrong answer are listed (a doctor is not served by a nursing desk, a pharmacist by a retail desk).
DESK_RULES = {
    "Doctor": r"doctor|medical|locum|physician|\bgp\b|clinical|healthcare|health|nhs|medic",
    "Pharmacist": r"pharm|health|clinical|medical|dispens|nhs|life sciences|medic",
    "Social worker": r"social|care|children|famil|safeguarding|local government|public sector|community",
    "Nurse": r"nurs|health|medical|clinical|care|nhs|midwi",
}

# "Teacher · maths not in title" (badge on the card): the agent's honest parent-role widen. Accepted when the title is the
# parent role and names no other specialism; a sibling subject ("Teacher of Science" for maths) still fails.
PARENT_LABEL_RE = r"(?P<parent>[A-Za-z][A-Za-z ]{1,30}?) · (?P<qual>[A-Za-z][A-Za-z .&/-]{1,30}?) not in title"
SUBJECT_WORDS = (r"math(?:s|ematics)?|numeracy|science|physics|chemistry|biology|english|literacy|history|geography|music|art|drama|"
                 r"\bpe\b|physical education|french|spanish|german|languages?|mfl|computing|computer science|\bre\b|religious|"
                 r"design technology|food|business|economics|psychology|sociology|politics|dance|textiles|photography")
