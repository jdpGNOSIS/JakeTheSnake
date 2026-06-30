import logging
import random
import re
from datetime import datetime

LOG = logging.getLogger("JakeTheSnake")

FIRST_NAMES_MALE = [
    "James","John","Robert","Michael","William","David","Richard","Joseph","Thomas","Christopher",
    "Charles","Daniel","Matthew","Anthony","Mark","Donald","Steven","Andrew","Paul","Joshua",
    "Kenneth","Kevin","Brian","George","Timothy","Ronald","Edward","Jason","Jeffrey","Ryan",
    "Jacob","Gary","Nicholas","Eric","Jonathan","Stephen","Larry","Justin","Scott","Brandon",
    "Benjamin","Samuel","Raymond","Gregory","Frank","Alexander","Patrick","Jack","Dennis","Jerry",
    "Tyler","Aaron","Jose","Nathan","Henry","Douglas","Peter","Adam","Zachary","Ethan",
    "Jeremy","Harold","Keith","Christian","Roger","Noah","Dylan","Kyle","Gabriel","Juan",
    "Austin","Luis","Carlos","Rafael","Victor","Mario","Eduardo","Sergio","Andre",
]

FIRST_NAMES_FEMALE = [
    "Mary","Patricia","Jennifer","Linda","Barbara","Elizabeth","Susan","Jessica","Sarah","Karen",
    "Lisa","Nancy","Betty","Margaret","Sandra","Ashley","Kimberly","Emily","Donna","Michelle",
    "Carol","Amanda","Melissa","Deborah","Stephanie","Rebecca","Sharon","Laura","Cynthia","Kathleen",
    "Angela","Amy","Anna","Brenda","Pamela","Emma","Nicole","Helen","Samantha","Katherine",
    "Christine","Debra","Rachel","Carolyn","Janet","Catherine","Maria","Olivia","Heather","Diana",
    "Julie","Joyce","Victoria","Kelly","Lauren","Christina","Ruth","Joan","Virginia","Rose",
    "Megan","Kayla","Alice","Evelyn","Lillian","Andrea","Grace","Jasmine","Brittany","Martha",
    "Sofia","Camila","Valentina","Isabella","Elena","Luna","Gabriela","Aria","Natalia",
]

LAST_NAMES = [
    "Smith","Johnson","Williams","Brown","Jones","Garcia","Miller","Davis","Rodriguez","Martinez",
    "Hernandez","Lopez","Gonzalez","Wilson","Anderson","Thomas","Taylor","Moore","Jackson","Martin",
    "Lee","Perez","Thompson","White","Harris","Sanchez","Clark","Ramirez","Lewis","Robinson",
    "Walker","Young","Allen","King","Wright","Scott","Torres","Nguyen","Hill","Flores",
    "Green","Adams","Nelson","Baker","Hall","Rivera","Campbell","Mitchell","Carter","Roberts",
    "Gomez","Phillips","Evans","Turner","Diaz","Parker","Cruz","Edwards","Collins","Reyes",
    "Stewart","Morris","Morales","Murphy","Cook","Rogers","Gutierrez","Ortiz","Morgan","Cooper",
    "Peterson","Bailey","Reed","Kelly","Howard","Ramos","Kim","Cox","Ward","Richardson",
    "Watson","Brooks","Chavez","Wood","James","Bennett","Gray","Mendoza","Ruiz","Hughes",
    "Price","Alvarez","Castillo","Sanders","Patel","Myers","Long","Ross","Foster","Jimenez",
    "Powell","Jenkins","Perry","Russell","Sullivan","Bell","Coleman","Butler","Henderson","Barnes",
    "Singh","Kapoor","Patel","Sharma","Verma","Malhotra","Mehta",
]

BIO_TEMPLATES = [
    "{interest} enthusiast \u2022 {city} \u2022 {job}",
    "{city} based {job} who loves {interest} and {hobby}",
    "Just living life in {city} | {interest} | {job}",
    "{interest} | {city} | {hobby}",
    "{job} by profession, {hobby} by passion. Based in {city}.",
    "Exploring {interest} | {city} | {job}",
    "{city} \u2022 {job} \u2022 {interest}",
    "Life is better with {interest} and {hobby} \u2022 {city}",
    "{interest} addict \u2022 {city} \u2022 {job}",
    "Creating, learning, growing. {interest} | {city}",
]

CITIES = [
    "New York","Los Angeles","Chicago","Houston","Phoenix","Philadelphia","San Antonio","San Diego",
    "Dallas","San Jose","Austin","Jacksonville","Fort Worth","Columbus","Charlotte","Indianapolis",
    "San Francisco","Seattle","Denver","Nashville","Oklahoma City","El Paso","Washington","Boston",
    "Las Vegas","Portland","Memphis","Louisville","Baltimore","Milwaukee","Albuquerque","Tucson",
    "Fresno","Sacramento","Mesa","Kansas City","Atlanta","Omaha","Colorado Springs","Raleigh",
    "Long Beach","Virginia Beach","Miami","Oakland","Minneapolis","Tampa","Tulsa","New Orleans",
    "London","Manchester","Liverpool","Sydney","Melbourne","Toronto","Vancouver","Montreal",
    "Berlin","Munich","Paris","Tokyo","Osaka","Singapore","Dubai","Amsterdam",
]

INTERESTS = [
    "Photography","Travel","Music","Art","Technology","Fitness","Cooking","Reading",
    "Gaming","Fashion","Sports","Film","Yoga","Dancing","Writing","Design",
    "Coffee","Nature","Hiking","Cycling","Running","Music Production","Digital Art",
    "Coding","Guitar","Piano","Baking","Pottery","Animation","Skateboarding",
]

JOBS = [
    "Software Engineer","Teacher","Graphic Designer","Registered Nurse","Student",
    "Marketing Manager","Content Writer","Photographer","Chef","Musician",
    "Architect","Entrepreneur","UX Designer","Project Manager","Fitness Coach",
    "Barista","Journalist","Civil Engineer","Doctor","Lawyer",
    "Product Manager","Data Analyst","Video Editor","Social Media Manager",
    "Artist","Consultant","Professor","Researcher","Pharmacist","Veterinarian",
]

HOBBIES = [
    "photography","reading","hiking","cooking","yoga","gaming","painting","cycling",
    "running","swimming","singing","dancing","traveling","skateboarding","surfing",
    "skiing","camping","gardening","baking","drawing","writing","meditation",
    "bird watching","rock climbing","kayaking","fishing","horseback riding",
]


class Persona:
    def __init__(self, full_name, username, bio, birthday, location, interests, job, gender):
        self.full_name = full_name
        self.username = username
        self.bio = bio
        self.birthday = birthday
        self.location = location
        self.interests = interests
        self.job = job
        self.gender = gender

    def first_name(self):
        return self.full_name.split()[0]

    def last_name(self):
        parts = self.full_name.split()
        return parts[-1] if len(parts) > 1 else ""

    def age(self):
        if not self.birthday:
            return 25
        born = datetime.strptime(self.birthday, "%Y-%m-%d")
        today = datetime.now()
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


class PersonaGenerator:
    def __init__(self, seed=None):
        if seed is not None:
            random.seed(seed)

    def generate(self, platform=None):
        gender = random.choice(["male", "female"])
        first_names = FIRST_NAMES_MALE if gender == "male" else FIRST_NAMES_FEMALE

        first = random.choice(first_names)
        last = random.choice(LAST_NAMES)
        full_name = f"{first} {last}"

        base_username = f"{first.lower()}.{last.lower()}"
        base_username = re.sub(r"[^a-z0-9.]", "", base_username)
        username = f"{base_username}{random.randint(10, 999)}"

        birthday = self._random_birthday()
        city = random.choice(CITIES)
        interest = random.choice(INTERESTS)
        job = random.choice(JOBS)
        hobby = random.choice(HOBBIES)
        bio = random.choice(BIO_TEMPLATES).format(
            interest=interest, city=city,
            job=job, hobby=hobby,
        )

        return Persona(
            full_name=full_name,
            username=username,
            bio=bio[:150],
            birthday=birthday,
            location=city,
            interests=[interest],
            job=job,
            gender=gender,
        )

    @staticmethod
    def _random_birthday():
        year = random.randint(1985, 2005)
        month = random.randint(1, 12)
        day = random.randint(1, 28)
        return f"{year:04d}-{month:02d}-{day:02d}"


persona_generator = PersonaGenerator()
