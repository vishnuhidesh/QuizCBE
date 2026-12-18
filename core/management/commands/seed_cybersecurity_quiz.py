from decimal import Decimal
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import User
from live_sessions.timed_challenge import get_or_create_timed_session
from questions.models import AnswerOption, Question
from quizzes.models import Quiz, QuizCategory, QuizHost


CYBERSECURITY_QUESTIONS = [
    # CATEGORY 1: HARDWARE HACKING AND WIRELESS SECURITY (Q1-Q10)
    (
        "Hardware Hacking and Wireless Security",
        "What is the primary purpose of a Flipper Zero?",
        [
            "To increase internet speed",
            "To interact with and test various wireless and access-control technologies",
            "To recover deleted files",
            "To create encrypted passwords",
        ],
        1,
        "Flipper Zero is a portable multi-tool used to interact with various wireless protocols and access-control technologies for experimentation and authorized security testing.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "Which technology is commonly used in contactless access cards?",
        [
            "HDMI",
            "RFID",
            "SATA",
            "VGA",
        ],
        1,
        "RFID uses radio waves to identify and communicate with tags, including many contactless access cards.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "What does NFC stand for?",
        [
            "Network File Connection",
            "Near Field Communication",
            "New Frequency Channel",
            "Network Frequency Control",
        ],
        1,
        "NFC stands for Near Field Communication. It enables short-range wireless communication between compatible devices.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "Which microcontroller is commonly used in IoT and wireless security projects and includes Wi-Fi and Bluetooth capabilities?",
        [
            "ESP32",
            "Arduino Mega",
            "Intel Core i5",
            "Raspberry Pi Pico (standard model)",
        ],
        0,
        "ESP32 is a microcontroller family with integrated wireless capabilities, including Wi-Fi and Bluetooth on supported variants.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "Which wireless capability is built into the ESP8266?",
        [
            "NFC",
            "Wi-Fi",
            "Cellular 5G",
            "Satellite communication",
        ],
        1,
        "ESP8266 is a low-cost microcontroller platform with built-in Wi-Fi connectivity, widely used in IoT projects.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "Which frequency band is commonly used by Bluetooth Classic and Bluetooth Low Energy?",
        [
            "900 MHz",
            "2.4 GHz ISM band",
            "5 GHz only",
            "60 GHz",
        ],
        1,
        "Bluetooth operates in the 2.4 GHz ISM band, which is shared by several other wireless technologies.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "What is the main purpose of a Bluetooth jammer?",
        [
            "To improve Bluetooth signal strength",
            "To disrupt Bluetooth communication",
            "To encrypt Bluetooth messages",
            "To increase Bluetooth range",
        ],
        1,
        "A Bluetooth jammer interferes with wireless communication. Deliberate jamming can disrupt legitimate communications and is generally unlawful without specific authorization.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "What does an RFID reader do?",
        [
            "Reads information from compatible RFID tags",
            "Generates Wi-Fi passwords",
            "Blocks mobile network signals",
            "Repairs damaged computer hardware",
        ],
        0,
        "An RFID reader communicates with compatible tags using radio frequency signals to retrieve their stored identification data.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "Which of the following is an example of a hardware-based security testing tool?",
        [
            "Flipper Zero",
            "Microsoft Word",
            "VLC Media Player",
            "Adobe Photoshop",
        ],
        0,
        "Flipper Zero is a hardware-based multi-tool that can be used for authorized security research involving supported wireless and access-control technologies.",
    ),
    (
        "Hardware Hacking and Wireless Security",
        "What is the primary purpose of an ESP32 development board in a security research project?",
        [
            "Running desktop operating systems",
            "Building and testing embedded and wireless applications",
            "Replacing enterprise firewalls",
            "Hosting large-scale databases",
        ],
        1,
        "ESP32 development boards are commonly used to prototype embedded systems, IoT applications, and wireless security experiments.",
    ),
    # CATEGORY 2: GENERAL CYBERSECURITY (Q11-Q20)
    (
        "General Cybersecurity",
        "What does the CIA triad represent in cybersecurity?",
        [
            "Control, Internet, Access",
            "Confidentiality, Integrity, Availability",
            "Cybersecurity, Intelligence, Authentication",
            "Communication, Identification, Authorization",
        ],
        1,
        "The CIA triad is a foundational security model. Confidentiality protects information from unauthorized access, integrity protects its accuracy, and availability ensures authorized users can access it.",
    ),
    (
        "General Cybersecurity",
        "What is phishing?",
        [
            "A method of compressing files",
            "A fraudulent attempt to steal sensitive information by impersonation",
            "A technique for improving network speed",
            "A method of encrypting hard drives",
        ],
        1,
        "Phishing involves deceptive messages or websites designed to trick people into revealing credentials, financial information, or other sensitive data.",
    ),
    (
        "General Cybersecurity",
        "Which type of malware encrypts a victim's files and demands payment for their recovery?",
        [
            "Spyware",
            "Adware",
            "Ransomware",
            "Rootkit",
        ],
        2,
        "Ransomware is malware that blocks access to files or systems, commonly through encryption, and demands a ransom.",
    ),
    (
        "General Cybersecurity",
        "What is the primary function of a firewall?",
        [
            "To physically cool a computer",
            "To monitor and control network traffic based on security rules",
            "To increase storage capacity",
            "To create user accounts",
        ],
        1,
        "A firewall filters network traffic according to configured rules to help prevent unauthorized communication.",
    ),
    (
        "General Cybersecurity",
        "What is encryption?",
        [
            "Converting readable data into an encoded form to protect its confidentiality",
            "Deleting unwanted files permanently",
            "Increasing internet bandwidth",
            "Compressing images",
        ],
        0,
        "Encryption transforms plaintext into ciphertext using a cryptographic algorithm and key, helping protect information from unauthorized access.",
    ),
    (
        "General Cybersecurity",
        "What does two-factor authentication (2FA) require?",
        [
            "Two usernames",
            "Two different authentication factors",
            "Two email addresses",
            "Two internet connections",
        ],
        1,
        "2FA requires two distinct authentication factors, such as something you know and something you have.",
    ),
    (
        "General Cybersecurity",
        "Which of the following is an example of a strong password practice?",
        [
            "Using your date of birth",
            "Reusing the same password everywhere",
            "Using a long, unique password for each account",
            "Using the word password123",
        ],
        2,
        "Long, unique passwords reduce the risk of credential reuse attacks. A password manager can help generate and store them.",
    ),
    (
        "General Cybersecurity",
        "What does SQL injection target?",
        [
            "Database queries",
            "Computer hardware",
            "Wireless signals",
            "Operating system updates",
        ],
        0,
        "SQL injection exploits improperly handled user input to manipulate SQL queries executed by an application.",
    ),
    (
        "General Cybersecurity",
        "What is the main purpose of antivirus software?",
        [
            "To increase CPU speed",
            "To detect, prevent, and remove malicious software",
            "To create websites",
            "To manage database backups",
        ],
        1,
        "Antivirus software identifies and helps prevent or remove malware using signatures, behavioral detection, and other security techniques.",
    ),
    (
        "General Cybersecurity",
        "What does HTTPS primarily provide for web communication?",
        [
            "Faster internet speed in every situation",
            "Encrypted communication and server authentication through TLS",
            "Complete protection against every cyberattack",
            "Automatic removal of malware",
        ],
        1,
        "HTTPS uses TLS to protect data in transit and authenticate the server. It does not guarantee that a website itself is trustworthy or free from vulnerabilities.",
    ),
    # CATEGORY 3: BLUE TEAMING AND SOC (Q21-Q30)
    (
        "Blue Teaming and SOC",
        "What is the primary responsibility of a Security Operations Center (SOC)?",
        [
            "Developing mobile applications",
            "Monitoring, detecting, investigating, and responding to security threats",
            "Designing computer hardware",
            "Managing employee salaries",
        ],
        1,
        "A SOC is responsible for continuous security monitoring, threat detection, incident investigation, and coordination of responses.",
    ),
    (
        "Blue Teaming and SOC",
        "What does SIEM stand for?",
        [
            "Security Information and Event Management",
            "System Internet Encryption Method",
            "Secure Infrastructure Endpoint Monitoring",
            "Security Intelligence Enterprise Module",
        ],
        0,
        "SIEM stands for Security Information and Event Management. It collects and analyzes security logs and events from multiple sources to identify suspicious activity.",
    ),
    (
        "Blue Teaming and SOC",
        "Which of the following is an open-source security monitoring platform?",
        [
            "Wazuh",
            "Microsoft Paint",
            "VLC Media Player",
            "Notepad",
        ],
        0,
        "Wazuh is an open-source security platform that provides capabilities such as endpoint monitoring, security configuration assessment, threat detection, and log analysis.",
    ),
    (
        "Blue Teaming and SOC",
        "What is the primary role of a SOC analyst?",
        [
            "Repairing computer monitors",
            "Investigating security alerts and identifying potential threats",
            "Designing company logos",
            "Developing video games",
        ],
        1,
        "SOC analysts review security events and alerts, investigate suspicious activity, assess incidents, and support incident response.",
    ),
    (
        "Blue Teaming and SOC",
        "What is a security alert?",
        [
            "A notification indicating potentially suspicious or security-relevant activity",
            "A routine software update",
            "A computer shutdown command",
            "A network cable connection",
        ],
        0,
        "Security alerts notify analysts about events that may indicate malicious or policy-violating activity and require investigation.",
    ),
    (
        "Blue Teaming and SOC",
        "What does EDR stand for?",
        [
            "Endpoint Detection and Response",
            "Electronic Data Recovery",
            "Enterprise Device Routing",
            "External Domain Registration",
        ],
        0,
        "EDR stands for Endpoint Detection and Response. It monitors endpoint activity to detect, investigate, and respond to threats.",
    ),
    (
        "Blue Teaming and SOC",
        "Where can a Windows administrator find security-related login events?",
        [
            "Windows Security Event Log",
            "Recycle Bin",
            "Device Manager",
            "Disk Management",
        ],
        0,
        "Windows Security Event Logs record security-related events, including successful and failed logon activity.",
    ),
    (
        "Blue Teaming and SOC",
        "What is the first general priority when responding to a suspected security incident?",
        [
            "Ignore the alert",
            "Follow the incident response process and assess the incident",
            "Immediately delete all logs",
            "Turn off every computer without assessment",
        ],
        1,
        "Incident response follows a structured process involving preparation, detection and analysis, containment, eradication, recovery, and lessons learned. Immediate actions depend on the incident and its impact.",
    ),
    (
        "Blue Teaming and SOC",
        "What does IOC stand for in threat intelligence?",
        [
            "Internet Operating Control",
            "Indicator of Compromise",
            "Internal Organization Code",
            "Information Output Channel",
        ],
        1,
        "An Indicator of Compromise is an observable artifact, such as a malicious IP address, file hash, or suspicious domain, that may indicate a security breach.",
    ),
    (
        "Blue Teaming and SOC",
        "A user account shows multiple failed login attempts followed by a successful login from an unfamiliar location. What should a SOC analyst do first?",
        [
            "Ignore the activity",
            "Investigate the login events and assess whether the account is compromised",
            "Delete the user's account immediately without investigation",
            "Disable the organization's entire network",
        ],
        1,
        "Multiple failed logins followed by an unusual successful login can indicate credential compromise. The analyst should investigate the source, account activity, and related events before determining the appropriate response.",
    ),
]


def ensure_cybersecurity_quiz() -> Quiz:
    """Idempotently create/verify the 30-question Cybersecurity Challenge quiz."""
    with transaction.atomic():
        main_cat, _ = QuizCategory.objects.get_or_create(
            name="Cybersecurity",
            defaults={
                "icon": "shield",
                "description": "Offensive security, defensive operations, networking, and OWASP challenges.",
            },
        )
        host = User.objects.filter(role__in=[User.Role.SUPER_ADMIN, User.Role.HOST]).first()

        quiz, created = Quiz.objects.get_or_create(
            join_code="CYBER30",
            defaults={
                "title": "Cybersecurity Challenge",
                "description": "Test your knowledge of hardware hacking, cybersecurity fundamentals, and blue-team operations.",
                "category": main_cat,
                "difficulty": Quiz.Difficulty.MEDIUM,
                "total_questions": 30,
                "max_duration_minutes": 10,
                "randomize_questions": False,
                "randomize_options": True,
                "negative_marking_enabled": False,
                "unanswered_penalty": Decimal("0"),
                "speed_bonus_enabled": False,
                "speed_bonus_max": Decimal("0"),
                "passing_score": Decimal("15.00"),
                "visibility": Quiz.Visibility.PUBLIC,
                "allow_multiple_attempts": False,
                "instant_result_publication": True,
                "status": Quiz.Status.PUBLISHED,
                "is_active": True,
                "created_by": host,
            },
        )

        if host:
            QuizHost.objects.get_or_create(quiz=quiz, user=host, defaults={"is_primary": True})

        if created or quiz.quiz_questions.count() == 0:
            _populate_cybersecurity_questions(quiz, host)

        get_or_create_timed_session(quiz)
        return quiz


def _populate_cybersecurity_questions(quiz: Quiz, host) -> None:
    subcats = {}
    for cat_name in (
        "Hardware Hacking and Wireless Security",
        "General Cybersecurity",
        "Blue Teaming and SOC",
    ):
        subcats[cat_name], _ = QuizCategory.objects.get_or_create(name=cat_name)

    for idx, (cat_name, q_text, opts, correct_idx, explanation) in enumerate(
        CYBERSECURITY_QUESTIONS, start=1
    ):
        q = Question.objects.create(
            quiz=quiz,
            category=subcats[cat_name],
            question_type=Question.QuestionType.SINGLE_MCQ,
            text=q_text,
            explanation=explanation,
            marks=Decimal("1.00"),
            negative_marks=Decimal("0.00"),
            time_limit_seconds=20,
            difficulty=Question.Difficulty.MEDIUM,
            order=idx,
            is_bank_question=(quiz.quiz_mode == Quiz.QuizMode.HOST_MANAGED),
            created_by=host,
        )
        for o_idx, opt_text in enumerate(opts):
            AnswerOption.objects.create(
                question=q,
                text=opt_text,
                is_correct=(o_idx == correct_idx),
                order=o_idx + 1,
            )

    quiz.total_questions = 30
    quiz.save(update_fields=["total_questions"])


def ensure_self_paced_cybersecurity_quiz() -> Quiz:
    """Idempotently create the Self-Paced 30-question Cybersecurity quiz."""
    with transaction.atomic():
        main_cat, _ = QuizCategory.objects.get_or_create(
            slug="cybersecurity",
            defaults={
                "name": "Cybersecurity",
                "description": "Offensive security, defensive operations, networking, and OWASP challenges.",
            },
        )
        host = User.objects.filter(role__in=[User.Role.SUPER_ADMIN, User.Role.HOST]).first()

        quiz, created = Quiz.objects.get_or_create(
            join_code="CYBER30SP",
            defaults={
                "title": "Cybersecurity Challenge (Self-Paced)",
                "description": "Test your knowledge of hardware hacking, cybersecurity fundamentals, and blue-team operations at your own pace.",
                "category": main_cat,
                "difficulty": Quiz.Difficulty.MEDIUM,
                "quiz_mode": Quiz.QuizMode.SELF_PACED,
                "is_timed": True,
                "total_questions": 30,
                "max_duration_minutes": 10,
                "allow_early_submit": True,
                "randomize_questions": False,
                "randomize_options": True,
                "negative_marking_enabled": False,
                "unanswered_penalty": Decimal("0"),
                "speed_bonus_enabled": False,
                "speed_bonus_max": Decimal("0"),
                "passing_score": Decimal("15.00"),
                "visibility": Quiz.Visibility.PUBLIC,
                "allow_multiple_attempts": False,
                "instant_result_publication": True,
                "show_score_after_submit": True,
                "show_answers_after_submit": True,
                "release_results_manually": False,
                "status": Quiz.Status.PUBLISHED,
                "is_active": True,
                "created_by": host,
            },
        )

        if host:
            QuizHost.objects.get_or_create(quiz=quiz, user=host, defaults={"is_primary": True})

        if created or quiz.quiz_questions.count() == 0:
            _populate_cybersecurity_questions(quiz, host)

        return quiz


class Command(BaseCommand):
    help = "Idempotently seed the 30-question Cybersecurity Challenge quizzes (Host-Managed and Self-Paced)."

    def handle(self, *args, **options):
        quiz = ensure_cybersecurity_quiz()
        sp_quiz = ensure_self_paced_cybersecurity_quiz()
        self.stdout.write(
            self.style.SUCCESS(
                f"Cybersecurity Challenge ready (id={quiz.id}, code={quiz.join_code}, questions={quiz.quiz_questions.count()}); "
                f"Self-Paced ready (id={sp_quiz.id}, code={sp_quiz.join_code}, questions={sp_quiz.quiz_questions.count()})"
            )
        )
