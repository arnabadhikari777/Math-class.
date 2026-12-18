# -*- coding: utf-8 -*-
"""Keep personal names exactly as stored.

The AI never has to spell a name: names are swapped for placeholders before the request, and the
stored strings are put back into the answer, so there is nothing for a model to translate.
"""
import re

STUDENT = "[[STUDENT_NAME]]"
ASSISTANT = "[[AI_NAME]]"
_EDGE = r"A-Za-z0-9_\u0980-\u09ff"

RULE = ("NAMES: the placeholder %s means the student's name and %s means your own name. Whenever you write "
        "either name, write the placeholder exactly as shown (keep the English letters and double square "
        "brackets), in any language. Never write, guess or translate the name itself." % (STUDENT, ASSISTANT))


def mask(text, student, assistant):
    pairs = sorted(((student, STUDENT), (assistant, ASSISTANT)), key=lambda p: -len(p[0] or ""))
    for name, token in pairs:
        if name and len(name) >= 3:        # very short names could also be maths symbols
            text = re.sub("(?<![%s])%s(?![%s])" % (_EDGE, re.escape(name), _EDGE), lambda m: token, text)
    return text


def restore(text, student, assistant):
    for key, name in (("STUDENT", student), ("AI", assistant)):
        # also accepts {{...}}, single brackets, the markdown-escaped underscore and a space or hyphen in place of
        # the underscore - the ways a model sometimes mangles the placeholder. The stored name is always put back.
        pattern = r"(?:\[\[|\{\{|\[|\{)\s*%s[\s\\_-]*NAME\s*(?:\]\]|\}\}|\]|\})" % key
        text = re.sub(pattern, lambda m: name or "", text, flags=re.I)
    return text
