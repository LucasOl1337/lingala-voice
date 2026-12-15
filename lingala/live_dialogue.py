"""In-memory interviews for /live. Only predefined prompts go to speech synthesis."""

import re
import unicodedata

from .dialogue import Interview


_PROMPTS = {
    "pt": {
        "consent": (
            "Olá! Vamos testar uma entrevista sobre vacinas. Use respostas fictícias. "
            "Participar é opcional. Você pode pular perguntas ou parar quando quiser. "
            "Você aceita participar?"
        ),
        "age": "Você tem dezoito anos ou mais?",
        "perception": "Quando você ouve a palavra vacina, o que vem à sua cabeça?",
        "probe": "O que fez você pensar nisso?",
        "unsure": "Tudo bem. O que você gostaria de saber sobre vacinas?",
        "information": "Em quem você confia para se informar sobre vacinas? Por quê?",
        "closing": "Antes de terminar, você quer acrescentar alguma coisa?",
        "completed": "Agradeço por compartilhar sua opinião. Até mais!",
        "stopped": "Vamos parar por aqui. Agradeço pelo seu tempo.",
        "clarify": "Desculpe, não entendi. ",
        "advice": "Estou aqui para ouvir sua opinião. Não posso dar orientações médicas. ",
    },
    "en": {
        "consent": (
            "Hi! We're testing an interview about vaccines. Please use made-up answers. "
            "Taking part is voluntary. You can skip questions or stop at any time. "
            "Do you agree to take part?"
        ),
        "age": "Are you eighteen or older?",
        "perception": "What comes to mind when you hear the word vaccine?",
        "probe": "What brought that to mind?",
        "unsure": "That's okay. What would you like to know about vaccines?",
        "information": "Who do you trust for information about vaccines? Why?",
        "closing": "Before we finish, is there anything else you'd like to add?",
        "completed": "Thank you for sharing your thoughts. Goodbye!",
        "stopped": "We'll stop here. Thank you for your time.",
        "clarify": "Sorry, I didn't catch that. ",
        "advice": "I'm here to listen. I can't give medical advice. ",
    },
}

# Same theme names and priority as Interview. A mention is not an endorsement.
_TOPICS = {
    "pt": {
        "pain": (r"dor(?:es)?|doi|doeu|doer|dolorid[ao]s?", "Você falou em dor. O que fez você pensar nisso?"),
        "fear": (r"medo|receio|temor|assustad[ao]s?", "Você mencionou o medo. Pode me contar mais?"),
        "trust": (r"(?:des)?confi(?:anca|o|a|ar|amos)", "O que faz você ter confiança numa informação?"),
        "cost": (r"precos?|custos?|custa|car[ao]s?|dinheiro", "Como o preço entra nessa questão?"),
        "protection": (r"protecao|proteg\w*|protejo|prevencao|prevenir", "O que você pensa sobre essa proteção?"),
        "side effects": (r"efeitos? (?:colaterais|colateral|adversos?)|reac(?:ao|oes) adversas?",
                         "O que você já ouviu sobre efeitos colaterais?"),
        "health workers": (r"medic[ao]s?|enfermeir[ao]s?|profissiona(?:l|is) de saude|agentes? de saude",
                           "O que você costuma ouvir dos profissionais de saúde?"),
    },
    "en": {
        "pain": (r"pains?|painful|hurts?|sore|aches?", "You mentioned pain. What brought that to mind?"),
        "fear": (r"fears?|afraid|scare[ds]?|scary|frightened", "You mentioned fear. Could you tell me more?"),
        "trust": (r"(?:mis|dis)?trust(?:s|ed|ing)?|trustworthy", "What makes you trust a source of information?"),
        "cost": (r"costs?|prices?|expensive|money", "How does cost come into it?"),
        "protection": (r"protect(?:s|ing|ed|ion)?|prevent(?:s|ing|ion)?",
                       "What do you think about that protection?"),
        "side effects": (r"side effects?|adverse (?:effects?|reactions?)",
                         "What have you heard about side effects?"),
        "health workers": (r"doctors?|nurses?|physicians?|health(?: ?care)? (?:workers?|professionals?)",
                           "What do you usually hear from health workers?"),
    },
}


def _words(text: str) -> str:
    # Keep question marks, ellipses, signs and noise out of affirmative matches.
    text = unicodedata.normalize("NFD", text.casefold()).replace("’", "'")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\.{2,}", "…", text)
    text = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text)
    return re.sub(r"[\s,.!]+", " ", text).strip()


_YES = {"pt": "sim", "en": "yes"}
_CONSENT = {
    "pt": r"(?:eu )?(?:aceito|concordo|consinto|(?:aceito|concordo em|quero) participar(?: da entrevista)?)",
    "en": r"i (?:do|accept|agree|consent|(?:agree|consent|want) to "
          r"(?:participate|take part)(?: in the interview)?)",
}
_UNSURE = {
    "pt": {"nao sei", "eu nao sei", "nao tenho certeza", "nao tenho a certeza", "nao sei dizer", "talvez"},
    "en": {"i don't know", "i dont know", "i do not know", "i'm not sure", "i am not sure", "not sure", "maybe"},
}
_NO = {"pt": r"nao|nunca|negativo", "en": r"no|nope|nah|not|never|don'?t"}

# Require a whole adult answer. Dates, other people's ages, future birthdays,
# ranges and conditional agreements do not open either gate.
_DIGITS = r"1[89]|[2-9][0-9]|1[01][0-9]"
_PT_AGE = (
    rf"(?:{_DIGITS}|dezoito|dezenove|dezanove|"
    r"(?:vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa)"
    r"(?: e (?:um|dois|tres|quatro|cinco|seis|sete|oito|nove))?)"
)
_EN_AGE = (
    rf"(?:{_DIGITS}|eighteen|nineteen|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?: (?:one|two|three|four|five|six|seven|eight|nine))?)"
)
_I_AM = r"(?:i am|i'm|im)"
_ADULT = {
    "pt": rf"(?:(?:eu )?(?:ja )?(?:tenho|fiz|completei) )?{_PT_AGE}(?: anos)?(?: ou mais)?|"
          r"(?:eu )?(?:ja )?(?:tenho mais de (?:18|dezoito)(?: anos)?|"
          r"sou (?:maior de (?:idade|(?:18|dezoito)(?: anos)?)|adult[ao]))",
    "en": rf"(?:{_I_AM} )?(?:over |at least )?{_EN_AGE}(?: years(?: old)?)?(?: or (?:older|over))?|"
          rf"{_I_AM} (?:an adult|of age)|(?:i|i've|i have) (?:just )?turned {_EN_AGE}",
}
_AGE_YES = {"pt": {"sim", "sim tenho", "sim eu tenho"}, "en": {"yes", "yes i am"}}

# A correction overrides an earlier yes, even in the last open answer. Only
# count a bare number at the age gate, not a mention of a child's age later.
_SMALL = r"[0-9]|1[0-7]"
_PT_MINOR = (
    rf"(?:{_SMALL}|um|dois|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|"
    r"catorze|quatorze|quinze|dez[ea]sseis|dez[ea]ssete)"
)
_EN_MINOR = (
    rf"(?:{_SMALL}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen)"
)
_MINOR = {
    "pt": rf"(?:tenho|fiz|completei) (?:(?:ainda|so|apenas) )*{_PT_MINOR}(?: anos?| na verdade|$)|"
          r"sou (?:ainda |de )?menor|nao sou (?:maior|adult[ao])|tenho menos de (?:18|dezoito)|"
          r"(?:nao (?:tenho|fiz|completei)(?: ainda)?|vou (?:fazer|completar)) (?:18|dezoito)",
    "en": rf"{_I_AM} (?:(?:actually|still|only|just) )*(?:{_EN_MINOR}(?! of)|(?:a )?(?:minor|child)|"
          r"underage|under ?(?:18|eighteen)|not (?:yet )?(?:18|eighteen|an adult))|"
          rf"i (?:just )?turned {_EN_MINOR}|(?:i (?:haven't|have not) (?:yet )?turned|i'll be|i will be|i turn) "
          r"(?:18|eighteen)",
}
_SHORT_MINOR = {
    "pt": rf"{_PT_MINOR}(?: anos?)?|menor de idade|menos de (?:18|dezoito)(?: anos)?",
    "en": rf"{_EN_MINOR}(?: years?(?: old)?)?|under ?(?:18|eighteen)|a minor",
}

# Search the whole turn for withdrawal, but do not confuse declining a vaccine
# with declining the interview. In particular, 'para' is also a preposition.
_STOP = {
    "pt": (
        r"stop|pare|parar por aqui|encerr(?:a|ar|e)|cancel(?:a|ar|e)|desisto|chega|para tudo|"
        r"(?:quero|vamos|pode|prefiro|preciso) (?:parar|terminar|sair|desistir|me retirar)|"
        r"(?:termin[ae]|fim d[ae]|para|parar) (?:a |esta |essa )?(?:entrevista|conversa|chamada)|"
        r"(?:retiro|revogo|retirar|revogar) (?:(?:o|a|meu|minha) )*(?:consentimento|autorizacao|permissao)|"
        r"(?:me recuso a|nao (?:quero|desejo|vou|aceito)) (?:mais )?(?:participar|continuar|prosseguir|"
        r"conversar|falar|ser gravad[ao])|nao (?:consinto|autorizo|concordo em participar|quero mais responder)|"
        r"apague|apaga|exclua|delete|nao (?:quero que (?:voce )?)?(?:me )?(?:grav|salv|guard|registr)(?:a|e|em)|"
        r"sem (?:gravar|gravacao)|nao quero (?:gravar|gravacao)|"
        r"(?:nao (?:quero(?: mais)?|aceito|concordo)|me recuso|parar|para|terminar)(?: por favor)?$"
    ),
    "en": (
        r"stop(?! (?:the )?(?:spread|diseases?|illness|virus|infections?)\b)|cancel|quit|"
        r"(?:end|finish|terminate|leave) (?:(?:this|the|our) )?(?:interview|call|conversation|session|test)|"
        r"end now|withdraw|revoke|i changed my mind|"
        r"i no longer (?:consent|agree|want to (?:participate|continue))|"
        r"i (?:refuse|decline) to (?:participate|continue|take part)|"
        r"(?:don'?t|do not|never) (?:consent|agree to (?:participate|take part)|"
        r"want to (?:continue|participate|take part|go on|do this|be recorded|answer (?:any )?more)|"
        r"record|save|keep|store)|"
        r"no (?:more )?recording|delete|erase|"
        r"(?:i (?:decline|refuse|don'?t agree|do not agree)|i'm done|end (?:this|it)|^(?:please )?end)(?: please)?$"
    ),
}
_SKIP = {
    "pt": r"(?:(?:posso|pode|quero|vamos) )?pul(?:a|e|ar)(?: (?:a pergunta|pergunta|(?:essa|esta)(?: pergunta)?))?|"
          r"passo|proxima(?: pergunta)?|(?:eu )?(?:prefiro nao|nao quero) responder"
          r"(?: (?:essa|esta)(?: pergunta)?)?",
    "en": r"(?:(?:can i|can you|let's|i want to) )?skip(?: (?:(?:the |this )?question|this|it|this one))?|"
          r"next(?: question)?|(?:i )?pass|i (?:don'?t want to|do not want to|prefer not to) "
          r"answer(?: that| this)?",
}
_REPEAT = {
    "pt": r"(?:(?:voce )?(?:pode|poderia) )?(?:repete|repita|repetir)(?: (?:a |essa |esta )?pergunta)?|"
          r"(?:eu )?nao (?:ouvi|entendi)|de novo|fale de novo",
    "en": r"(?:(?:can|could|would) you (?:please )?)?(?:repeat(?: that| the question| this question| it)?|"
          r"say that again)|"
          r"i didn'?t (?:hear|understand|catch)(?: that)?|pardon|what was the question",
}
_ADVICE = {
    "pt": r"(?:devo|preciso) (?:tomar|me vacinar|vacinar|fazer)|voce (?:recomenda|aconselha)|qual vacina devo",
    "en": r"should (?:i|we)|do i need to|what do you recommend|can you recommend|what would you advise",
}


def _mentions(lang: str, words: str):
    for theme, (pattern, prompt) in _TOPICS[lang].items():
        if re.search(rf"\b(?:{pattern})\b", words):
            yield theme, prompt


class _WebInterview(Interview):
    """Keep the web disclosure for every repeat, including clarification."""

    def __init__(self, opening: str):
        super().__init__()
        self._opening = opening

    def start(self) -> str:
        if not self.done and not self._prompt:
            self._prompt = self._opening
        return self._prompt


class _Rules(_WebInterview):
    def __init__(self, lang: str):
        self.lang = lang
        self.prompts = _PROMPTS[lang]
        super().__init__(self.prompts["consent"])

    def _finish(self, status: str) -> str:
        super()._finish(status)  # Same terminal state and data clearing as Interview.
        return self.prompts["completed" if status == "completed" else "stopped"]

    def _gate(self, words: str) -> str:
        lang = self.lang
        if self.stage == "consent":
            reassurance = "sem problema" if lang == "pt" else "no problem"
            if words == reassurance:
                return self._repeat(self.prompts["clarify"])
            words = words.removesuffix(" " + reassurance)
        if re.search(rf"\b(?:{_NO[lang]})\b", words):
            if self.stage == "consent":
                self._consent = False
                return self._finish("declined")
            self._eligible = False
            return self._finish("ineligible")
        statement = words.removeprefix(_YES[lang] + " ")
        if self.stage == "consent":
            if words == _YES[lang] or re.fullmatch(_CONSENT[lang], statement):
                self._consent = True
                return self._ask("age", self.prompts["age"])
        elif words in _AGE_YES[lang] or re.fullmatch(_ADULT[lang], statement):
            self._eligible = True
            return self._ask("perception", self.prompts["perception"])
        return self._repeat(self.prompts["clarify"])

    def respond(self, text: str) -> str:
        if self.done:
            return ""
        lang = self.lang
        words = _words(text)
        command = words.rstrip("?").strip()
        please = "por favor" if lang == "pt" else "please"
        command = command.removeprefix(please + " ").removesuffix(" " + please)
        if re.search(rf"\b(?:{_STOP[lang]})\b", command):
            self._consent = False
            return self._finish("declined" if self.stage == "consent" else "withdrawn")
        if re.search(rf"\b(?:{_MINOR[lang]})\b", words) or (
            self.stage == "age" and re.fullmatch(_SHORT_MINOR[lang], words.removeprefix(_YES[lang] + " "))
        ):
            self._eligible = False
            return self._finish("ineligible")
        if not self._prompt:
            return self.start()  # Never accept a yes before disclosure.
        if not any(c.isalnum() for c in words) or re.fullmatch(_REPEAT[lang], command):
            return self._repeat()
        skip = re.fullmatch(_SKIP[lang], command)
        if self.stage in ("consent", "age"):
            if skip:
                return self._finish("unconfirmed")
            if command in _UNSURE[lang]:
                return self._repeat(self.prompts["clarify"])
            return self._gate(words)

        if self.stage == "perception":
            statement = words.removeprefix(_YES[lang] + " ")
            if re.fullmatch(_ADULT[lang], statement) and re.search(
                r"\b(?:i|im|tenho|fiz|completei|sou)\b", statement
            ):
                return self._repeat()
        if re.search(rf"\b(?:{_ADVICE[lang]})\b", words):
            return self._repeat(self.prompts["advice"])
        if not skip:
            self._answers[self.stage] = text
            if self.stage == "perception":
                probe = next((q for _, q in _mentions(lang, words)), self.prompts["probe"])
                return self._ask("probe", self.prompts["unsure"] if command in _UNSURE[lang] else probe)
        if self.stage in ("perception", "probe"):
            return self._ask("information", self.prompts["information"])
        if self.stage == "information":
            return self._ask("closing", self.prompts["closing"])
        return self._finish("completed")

    def result(self) -> dict:
        answers = self._answers.copy() if self._status == "completed" else {}
        themes = dict.fromkeys(
            theme for text in answers.values() for theme, _ in _mentions(self.lang, _words(text))
        )
        return dict(status=self._status, consent=self._consent, eligible=self._eligible,
                    answers=answers, themes=list(themes))


def make_interview(lang: str) -> Interview:
    """New, independent call. The bridge maps in_progress to active on the wire."""
    if lang == "ln":
        from .web import WEB_OPENING
        return _WebInterview(WEB_OPENING)
    if lang in ("pt", "en"):
        return _Rules(lang)
    raise ValueError("unsupported interview language")
