"""A short Lingala interview. One in-memory instance per call, no I/O."""

import re
import unicodedata


OPENING = (
    "Mbote! Tozali kosala bolukiluki na ntina na mangwele. "
    "Kosangana ezali na bolingi na yo. "
    "Tokobomba mongongo mpe biyano na yo kaka na ordinatere oyo. "
    "Okoki koleka motuna to kotika lisolo ntango nyonso. "
    "Ondimi kosangana mpe ete tobomba yango?"
)
AGE = "Osili kokokisa mbula zomi na mwambe?"
PERCEPTION = "Matondi. Soki oyoki liloba mangwele, okanisaka nini?"
INFORMATION = "Matondi. Mpo na bansango ya mangwele, otyelaka nani motema? Mpo na nini?"
CLOSING = "Liboso tosukisa, nini mosusu olingi kobakisa?"
GOODBYE = "Matondi mingi mpo na ntango na yo. Tikala malamu!"
STOPPED = "Totiki awa. Tokobomba eloko te. Matondi, tikala malamu!"


def _normalize(text: str) -> str:
    # Only for matching. Do not strip arbitrary noise, signs or question marks
    # to turn an uncertain answer (e.g. 'oui?') into an affirmative.
    text = unicodedata.normalize("NFD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("ɛ", "e").replace("ɔ", "o")
    text = re.sub(r"\.{2,}", "…", text)
    text = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text)
    return re.sub(r"[\s,.'’!]+", " ", text).strip()


# An affirmative must match the entire utterance. In particular, neither a
# 'yes' prefix nor the absence of a detected negative is sufficient.
_YES = {"ee", "oui"}
_CONSENT = {"nandimi", "nandimi kosangana", "j accepte", "je consens", "je suis d accord"}
_NO_PROBLEM = r"(?:likambo te|pas de probleme)"
_NO = re.compile(r"\b(te|non|pas|jamais)\b")
_UNSURE = {
    "nayebi te", "nayebi te mpenza", "je ne sais pas", "je sais pas",
    "je ne suis pas sur", "je ne suis pas sure",
}

# Refusing storage alone cancels participation. Apostrophes become spaces,
# so n'enregistrez and ne m'enregistrez share the same verb and negation.
_NO_RECORDING = re.compile(
    r"\b(?:(?:gard|conserv|enregistr)e[rz]? (?:pas|plus|rien|jamais)|"
    r"(?:pas|plus) d enregistrement|(?:bo|to)?(?:ko)?bomba\b.*\bte)\b"
)
_STOP = re.compile(
    r"\b(?:stop|(?:arrete|annule|efface|supprime)[rz]?|arretons|je me retire|"
    r"je retire mon ?(?:accord|consentement)|botika|tika|totika|natiki|tosuka|tosukisa|tokata|"
    r"nalingi (?:kotika(?:li ?solo)?|kosuka))\b"
)
_PARTICIPATE = r"(?:kokoba|kosangana|koloba|kosolola|continuer|participer)"
_DECLINE = re.compile(
    r"\b(?:je refuse|je decline|je (?:n )?accepte (?:plus|pas)|"
    r"je (?:ne )?(?:consens (?:plus|pas)|suis (?:plus|pas) d accord)|"
    rf"je (?:ne )?veux (?:plus|pas {_PARTICIPATE})|na ?boyi|"
    rf"(?:nalingi|na ?ndimi|nakokoba) (?:lisusu )?(?:{_PARTICIPATE} )?"
    r"(?:(?:lisolo(?: oyo)?|na yo) )?(?:lisusu )?te)\b"
)

# Only exclude explicit non-interview objects in open answers. A stop
# elsewhere in the turn still counts, even after a long answer.
_VACCINE = r"(?:(?:le|les|la|de|des) )?(?:mangwele|vaccins?|vaccination)"
_TOPICAL = re.compile(
    rf"\b(?:(?:(?:nalingi|na ?ndimi) te|na ?boyi|je refuse|je (?:ne )?veux (?:plus|pas)|"
    rf"je (?:ne )?suis (?:plus|pas) d accord avec) {_VACCINE}|natiki kobanga|"
    r"kobomba (?:makambo|bansango) ya mangwele te|je veux plus (?:d informations?|de details)|"
    r"a arreter (?:la maladie|les maladies|le virus))\b"
)
_SKIP = {
    "leka", "toleka", "toleka motuna oyo", "motuna mosusu", "nalingi koyanola te",
    "passe", "passez", "je passe", "je passe cette question", "suivant", "question suivante",
    "je ne veux pas repondre", "je prefere ne pas repondre",
}
_REPEAT = {
    "zongela", "ezongela", "zongela motuna", "zongela naino", "okoki kozongela motuna",
    "loba lisusu", "nayoki te", "repete", "repetez", "arepete", "pardon",
}

# Self-reported age only. A date, future birthday, relative's age or range
# must not match just because it contains the number 18.
_AGE = re.compile(
    r"(?:(?:naza(?:li)? na )?mbula |j ai )?"
    r"([1-9][0-9]?|1[01][0-9]|dix (?:sept|huit|neuf)|vingt|"
    r"zomi na (?:sambo|nsambo|mwambe|libwa))"
    r"(?: ans)?"
)

# A correction can come even in the last open answer. Require first-person
# evidence, not just a mention of a child's age. Don't split zomi na mwambe (18).
_ONE_TO_SEVEN = r"moko|mibale|misato|minei|mitano|motoba|n?sambo"
_MINOR = (
    r"(?:[1-9]|1[0-7]|un|deux|trois|quatre|cinq|six|sept|huit|neuf|"
    r"dix(?: sept|(?! (?:huit|neuf)))|onze|douze|treize|quatorze|quinze|seize|"
    rf"{_ONE_TO_SEVEN}|mwambe|libwa|zomi(?: na (?:{_ONE_TO_SEVEN})|(?! na )))"
)
_EIGHTEEN = r"(?:18|dix huit|zomi na mwambe)"
_TURNED = r"(?:nakokisi|nasili kokokisa)"
_I_HAVE = rf"(?:naza(?:li)? na|j ai|je n ai|{_TURNED})"
_MINOR_REPORT = re.compile(rf"\b{_I_HAVE} (?:que )?(?:mbula {_MINOR}|{_MINOR} ans?)\b")
_NOT_ADULT = re.compile(
    r"\b(?:je suis mineure?|je (?:ne )?suis pas majeure?|naza(?:li)? mwana|"
    rf"{_I_HAVE} (?:moins de|pas) {_EIGHTEEN} ans|"
    rf"{_I_HAVE} (?:mbula )?{_EIGHTEEN}(?: ans)? te|{_TURNED} te)\b"
)
_AGE_PARTICLES = re.compile(r"\b(?:naino|kaka|encore|meme|seulement|toujours) ")


def _is_minor(words: str, *, age_gate: bool) -> bool:
    # Never discard modifiers to *approve* consent or age. A short answer is
    # evidence of the speaker's age only when directly answering that question.
    check = _AGE_PARTICLES.sub("", words)
    if _MINOR_REPORT.search(check) or _NOT_ADULT.search(check):
        return True
    return age_gate and bool(re.fullmatch(rf"(?:(?:ee|oui) )?(?:mbula )?{_MINOR}(?: ans?)?", check))


# Require a complete first-person age for spoken tens, including when ASR
# drops the nasal onset of ntuku. Never infer adulthood from a loose fragment.
_TENS_LN = r"mibale|misato|minei|mitano|motoba|n?sambo|mwambe|libwa"
_UNITS_FR = r"deux|trois|quatre|cinq|six|sept|huit|neuf"
_TEENS_FR = r"dix(?: (?:sept|huit|neuf))?|douze|treize|quatorze|quinze|seize"
_TENS_FR = (
    rf"(?:vingt|trente|quarante|cinquante|soixante|septante|huitante|nonante)(?: (?:et un|{_UNITS_FR}))?|"
    rf"soixante (?:et onze|{_TEENS_FR})|quatre vingts?|quatre vingt (?:un|{_UNITS_FR}|onze|{_TEENS_FR})"
)
_ADULT = re.compile(
    rf"{_TURNED}(?: mbula (?:zomi na mwambe|18))?|"
    rf"naza(?:li)? na mbula n?tuku (?:{_TENS_LN})(?: na (?:moko|{_TENS_LN}))?|"
    rf"je suis majeure?|j ai (?:plus de (?:18|dix huit)|{_TENS_FR}) ans"
)


def _adult(words: str) -> bool | None:
    statement = re.sub(r"^(?:ee|oui) ", "", words)
    if words in _YES or _ADULT.fullmatch(statement):
        return True
    if match := _AGE.fullmatch(statement):
        age = match[1]
        if age.isdigit():
            return int(age) >= 18
        return age not in {"dix sept", "zomi na sambo", "zomi na nsambo"}
    return None


def _restates_age(words: str) -> bool:
    # Only a standalone, explicit age report. A bare yes or number, a
    # relative's age or a longer opinion mentioning age is still an answer.
    return _adult(words) is True and bool(re.search(
        rf"\b(?:naza(?:li)? na mbula|j ai .+ ans|je suis majeure?|{_TURNED} mbula)\b", words
    ))


# Topic labels denote mentions only, not agreement, sentiment or medical facts.
# The same evidence chooses the probe and tags the verbatim responses.
_TOPICS = {
    "pain": (r"m?pasi|douleurs?|mal au bras", "Olobeli pasi. Nini etindi yo okanisa yango?"),
    "fear": (r"bobangi|kobanga|[nb]abangaka|nabangi|peur|crainte", "Nini etindi yo olobela kobanga?"),
    "trust": (r"confiance|mefiance|nat(?:e?y|i)elaka (?:\w+ ){0,8}motema",
              "Mpo na yo, kotyela moto motema elimboli nini?"),
    "cost": (r"mbongo|ntalo|talo|prix|coute?|cher", "Olobeli ntalo. Yebisa ngai ndenge ezali epai na bino."),
    "protection": (r"kobatela|ebatelaka|protection|proteger?", "Olobeli kobatela. Okanisi nini mpo na yango?"),
    "side effects": (r"effets? (?:secondaires?|indesirables?)|(?:fievre|nzoto moto) sima ya mangwele",
                     "Oyoki nini mpo na makambo oyo ekoki koya sima ya mangwele?"),
    "health workers": (r"monganga|minganga|medecins?|infirmiere?s?",
                       "Olobeli minganga. Masolo nini oyokaka epai na bango?"),
}


def _mentions(words: str):
    for topic, (pattern, question) in _TOPICS.items():
        if re.search(rf"\b(?:{pattern})\b", words):
            yield topic, question


def _probe(words: str) -> str:
    if words in _UNSURE:
        return "Likambo te. Olingi koyeba nini na ntina na mangwele?"
    question = next((q for _, q in _mentions(words)), "Nini etindi yo okanisa bongo?")
    return question + " Soki olingi, yebisa ngai mingi lisusu."


def _asks_for_advice(words: str) -> bool:
    if re.search(r"\b(?:dois je|est ce que je dois|conseillez moi)\b", words):
        return True
    # 'Nasengeli' can also introduce a statement of responsibility.
    return bool(re.search(r"\bnasengeli\b", words) and
                re.search(r"\?|\b(?:nini|wapi|kozwa|komela)\b", words))


class Interview:
    """Call start(), then respond() once per final transcript, including silence."""

    def __init__(self):
        self.stage = "consent"
        self._status = "in_progress"
        self._consent = None
        self._eligible = None
        self._answers: dict[str, str] = {}
        self._prompt = ""
        self._retried = False

    @property
    def done(self) -> bool:
        return self.stage == "done"

    def start(self) -> str:
        if not self.done and not self._prompt:
            self._prompt = OPENING
        return self._prompt

    def _ask(self, stage: str, prompt: str) -> str:
        self.stage, self._prompt = stage, prompt
        self._retried = False
        return prompt

    def _finish(self, status: str) -> str:
        self._status = status
        self._ask("done", "")
        if status == "completed":
            return GOODBYE
        self._answers.clear()
        return STOPPED

    def _repeat(self, prefix: str = "") -> str:
        if self._retried:
            return self._finish("unconfirmed" if self.stage in ("consent", "age") else "incomplete")
        self._retried = True
        return prefix + self._prompt

    def _gate(self, words: str) -> str:
        if self.stage == "consent":
            # Reassurance isn't a refusal, but only an exact suffix may accompany a yes.
            if _NO.search(re.sub(rf"\b{_NO_PROBLEM}\b", " ", words)):
                self._consent = False
                return self._finish("declined")
            words = re.sub(rf" {_NO_PROBLEM}$", "", words)
            statement = re.sub(r"^(?:ee|oui) ", "", words)
            if words in _YES or statement in _CONSENT:
                self._consent = True
                return self._ask("age", AGE)
        else:
            self._eligible = _adult(words)
            if self._eligible is False or _NO.search(words):
                self._eligible = False
                return self._finish("ineligible")
            if self._eligible is True:
                return self._ask("perception", PERCEPTION)
        return self._repeat("Limbisa, nasosoli malamu te. ")

    def respond(self, text: str) -> str:
        """Return the next prompt or the final spoken goodbye. Never reopen a call."""
        if self.done:
            return ""
        words = _normalize(text)
        check = words if self.stage in ("consent", "age") else _TOPICAL.sub(" ", words)
        if _NO_RECORDING.search(check) or _STOP.search(check) or _DECLINE.search(check):
            self._consent = False
            return self._finish("declined" if self.stage == "consent" else "withdrawn")
        if _is_minor(words, age_gate=self.stage == "age"):
            self._eligible = False
            return self._finish("ineligible")
        if not self._prompt:
            return self.start()  # Never accept an unsolicited yes before disclosure.
        command = words.rstrip("?").removesuffix(" s il vous plait").strip()
        # The recognizer can render an isolated 'Arrêtez' this way. Do not
        # claim an explicit withdrawal, but don't retain the interview either.
        if command == "amente":
            self._consent = None
            return self._finish("unconfirmed")
        # 'Tolela' and 'je pas' may be mistranscribed skips. Clarify once
        # rather than silently skipping a question or recording an answer.
        if not any(c.isalnum() for c in words) or command in _REPEAT or command in {"tolela", "je pas"}:
            return self._repeat()
        if self.stage in ("consent", "age"):
            if command in _SKIP:
                return self._finish("unconfirmed")
            if words in _UNSURE:
                return self._repeat()
            return self._gate(words)

        if self.stage == "perception" and _restates_age(words):
            return self._repeat()

        if _asks_for_advice(words):
            return self._repeat("Nazali awa mpo na koyoka yo, mpo na kopesa toli ya monganga te. ")

        if command not in _SKIP:
            self._answers[self.stage] = text
            if self.stage == "perception":
                return self._ask("probe", _probe(words))
        if self.stage in ("perception", "probe"):
            return self._ask("information", INFORMATION)
        if self.stage == "information":
            return self._ask("closing", CLOSING)
        return self._finish("completed")

    def result(self) -> dict:
        """Release copies of the qualitative data only on normal completion."""
        answers = self._answers.copy() if self._status == "completed" else {}
        themes = dict.fromkeys(
            topic for text in answers.values() for topic, _ in _mentions(_normalize(text))
        )
        return {
            "status": self._status,
            "consent": self._consent,
            "eligible": self._eligible,
            "answers": answers,
            "themes": list(themes),
        }
