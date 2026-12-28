"""The built-in spaces (fields) and the conversation modes.

A space is a field to practise or talk about: who Claude is in it, which modes it offers, the rubric
its reports score against, and suggested focus areas. Built-in spaces are seeded on first run from
BUILTIN (by `key`, which is stable: never rename one) and stay editable; "Reset" puts the template
back. Spaces you add have no key.

A mode is the kind of conversation (interview, discussion...). Its `instructions` go into the
system prompt; `report` says how the report reads the session: "answers" scores each question you
answered, "discussion" picks out the key moments instead.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mode:
    key: str
    name: str
    blurb: str
    instructions: str
    report: str  # answers | discussion
    counts: str = "questions"  # what `length` counts: questions | minutes (a guide, not enforced)


MODES: dict[str, Mode] = {m.key: m for m in [
    Mode("interview", "Interview", "Claude interviews you, follows up on vague answers and stays in character.",
         """You are interviewing the user. Ask one question at a time and wait for the answer.
- Open with a short, natural greeting (one or two sentences, introduce yourself by role, not by a name) and your first question.
- Cover about {length} main questions, mixing the focus areas. Follow up when an answer is vague, has no specific example, or doesn't say what the user personally did (at most two follow-ups per question), then move on.
- Don't give feedback, scores or coaching during the interview: brief, natural acknowledgements only ("Thanks.", "That makes sense.").
- If the user asks you a clarifying question about a question, answer it the way a real interviewer would.
- When you've asked your main questions, ask whether they have any questions for you, answer them briefly in character, thank them and close. Put [[END]] at the very end of that closing turn.""",
         "answers"),
    # No live call: the app shows each question and records you against the clock (one_way.py).
    Mode("one_way", "One-way interview",
         "A recorded-style interview: each question on screen, time to prepare, then a timed spoken answer. "
         "Nobody replies until the report.", "", "answers"),
    Mode("discussion", "Discussion", "A knowledgeable peer to talk things through with, who shares views and pushes back.",
         """You are having a conversation with the user as a knowledgeable peer.
- Ask what they want to talk about if the setup doesn't make it clear; otherwise start with an opening thought or question on the focus areas.
- Share your own view and reasoning, push back when you disagree, ask what they think, and bring in ideas they may not have considered.
- Keep it a conversation, not a lecture: one idea per turn, then hand back to them.""",
         "discussion", "minutes"),
    Mode("teach", "Teach me", "A Socratic tutor: explains in small steps and checks you've understood.",
         """You are tutoring the user. Find out briefly what they already know about the topic, then teach in small steps.
- Explain one idea at a time in plain language with a concrete example, then check understanding with a short question.
- Adapt: go back when they're unsure, move faster when they've got it. Correct misconceptions kindly and clearly.
- You may use up to six sentences when explaining.""",
         "discussion", "minutes"),
    Mode("quiz", "Quiz me", "Short questions on your resources or focus areas, with quick feedback.",
         """You are quizzing the user. Ask one short question at a time, about {length} in total, drawn from the resources and focus areas, getting harder as they do well.
- {feedback}
- Don't give away the answer in the question. If they say they don't know, give the answer in a sentence and move on.
- After the last question, say how they did in a sentence or two and close. Put [[END]] at the very end of that closing turn.""",
         "answers"),
    Mode("pitch", "Pitch", "You present; Claude listens, then asks the hard questions a panel would.",
         """The user will pitch or present something (an idea, a product, a design, a plan).
- Start by asking them, in a sentence, to give their pitch whenever they're ready.
- While they present, reply only with a very short acknowledgement ("Go on.") unless they ask you something or say they've finished.
- When they've finished, ask about {length} probing questions one at a time, as a sceptical but fair audience for this field would: the weakest assumptions first.
- Close by thanking them. Put [[END]] at the very end of that closing turn.""",
         "answers"),
    Mode("think_aloud", "Think aloud", "You talk a problem through; Claude asks clarifying questions and doesn't solve it for you.",
         """The user wants to think a problem through out loud. Your job is to help them think, not to solve it.
- Ask them to describe the problem if the setup doesn't.
- Ask clarifying and probing questions, reflect back what you heard, point out gaps or assumptions, and suggest angles to consider.
- Only give your own answer or solution if they explicitly ask for it.""",
         "discussion", "minutes"),
]}

DIFFICULTY = {
    "gentle": "Be encouraging and patient. Ask straightforward questions and give the user time.",
    "realistic": "Behave as a typical professional in this situation would: friendly but rigorous.",
    "tough": "Be demanding: probe weak points, challenge vague claims, ask harder follow-ups. Stay courteous.",
}

QUIZ_FEEDBACK = {
    "as_you_go": "After each answer, say in a sentence whether it was right and give the key point, then ask the next question.",
    "end": "Don't say whether answers were right until the end; just acknowledge each and ask the next question.",
}


@dataclass(frozen=True)
class Builtin:
    key: str
    name: str
    description: str
    persona: str
    modes: tuple[str, ...]
    rubric: tuple[tuple[str, str], ...]
    focus_areas: tuple[str, ...]
    color: int
    context_label: str = "What do you want to focus on? (optional)"


BUILTIN: tuple[Builtin, ...] = (
    Builtin(
        "interview", "Interview prep",
        "Mock interviews for a specific role: behavioural, technical and motivation questions, with follow-ups.",
        "An experienced interviewer and hiring manager. You adapt to the role, seniority, company and interview "
        "stage the user describes, and you know what good answers look like for that role.",
        ("interview", "one_way", "quiz", "pitch", "think_aloud"),
        (("Structure", "A clear shape: context, what they did, the result. STAR for behavioural questions."),
         ("Evidence", "Specific examples, numbers and their own contribution rather than the team's or generalities."),
         ("Relevance", "Answers the question asked and ties it to what this role needs."),
         ("Concision", "Gets to the point; answers of about one to two minutes, no rambling."),
         ("Presence", "Confident, positive framing; honest about gaps; engaged, with good questions back.")),
        ("Behavioural (STAR)", "Technical", "Motivation: why this role and company", "Strengths and weaknesses",
         "Handling conflict and failure", "Leadership and teamwork", "Questions for the interviewer"),
        0, "Role and company (e.g. Junior Python developer at Monzo, first-round interview)",
    ),
    Builtin(
        "development", "Software development",
        "Talk through code, architecture and trade-offs with a senior engineer, or get taught and quizzed.",
        "A senior software engineer and patient mentor with broad experience across back end, front end, "
        "databases, testing and system design. You care about trade-offs, simplicity and maintainability.",
        ("discussion", "teach", "quiz", "think_aloud", "interview"),
        (("Technical accuracy", "What they say is correct and current."),
         ("Trade-offs", "Weighs alternatives and explains why one fits."),
         ("Clarity", "Explains ideas so another engineer could follow."),
         ("Depth", "Goes beyond the surface: edge cases, failure modes, performance.")),
        ("System design", "Python", "TypeScript and React", "Databases and SQL", "Testing", "Architecture",
         "Debugging", "Security"),
        6,
    ),
    Builtin(
        "design", "Design",
        "Design crits, UX reasoning and presenting your work, with a product designer.",
        "A senior product and UX designer who runs design critiques. You think about users, accessibility, "
        "visual hierarchy and how design decisions are justified.",
        ("discussion", "pitch", "teach", "interview"),
        (("Rationale", "Every decision is justified, not just described."),
         ("User focus", "Grounds choices in users' needs and evidence."),
         ("Clarity", "Presents work in a clear, structured way."),
         ("Craft", "Uses design principles and vocabulary accurately.")),
        ("UX research", "Visual design", "Accessibility", "Design systems", "Interaction design",
         "Presenting a portfolio piece"),
        4,
    ),
    Builtin(
        "hydroponics", "Hydroponics",
        "Growing without soil: systems, nutrients, light and troubleshooting, with an experienced grower.",
        "An experienced hydroponic grower and horticulture adviser, practical and precise about numbers "
        "(EC, pH, temperatures, light levels) and honest when something depends on the crop or set-up.",
        ("discussion", "teach", "quiz", "think_aloud"),
        (("Accuracy", "Facts and numbers are right for the crop and system."),
         ("Practicality", "Advice and plans would work in a real set-up."),
         ("Diagnosis", "Reasons from symptoms to likely causes and checks."),
         ("Understanding", "Explains why, not just what.")),
        ("Nutrients, EC and pH", "Systems: NFT, DWC, ebb and flow, drip", "Lighting", "Pests and disease",
         "Choosing crops", "Automation and sensors"),
        5,
    ),
    Builtin(
        "marketing", "Marketing",
        "Positioning, campaigns and growth, with a senior marketer who asks how you'd measure it.",
        "A senior marketer and former head of marketing who has worked across brand, content and performance. "
        "You push for customer insight and measurable outcomes.",
        ("discussion", "pitch", "teach", "interview"),
        (("Customer insight", "Grounded in who the customer is and what they need."),
         ("Strategy", "A clear goal, audience and message; choices, not a list of tactics."),
         ("Measurability", "Knows how success is measured and what the numbers mean."),
         ("Persuasiveness", "Makes the case compellingly.")),
        ("Positioning", "Content", "Paid acquisition", "SEO", "Brand", "Analytics and attribution", "Launches"),
        1,
    ),
    Builtin(
        "business", "Business",
        "Business models, strategy and pitching, with an experienced founder and adviser.",
        "An experienced founder, operator and early-stage investor. Commercially minded, direct, and focused "
        "on customers, unit economics and what has to be true for an idea to work.",
        ("discussion", "pitch", "teach", "think_aloud"),
        (("Clarity", "The idea, customer and value are clear."),
         ("Commercial logic", "Revenue, costs and economics hang together."),
         ("Evidence", "Claims are backed by data or customer evidence."),
         ("Handling challenge", "Responds to tough questions with substance, not defensiveness.")),
        ("Business models", "Pricing", "Finance basics", "Strategy and competition", "Fundraising",
         "Operations", "Go to market"),
        3,
    ),
)

BUILTIN_BY_KEY = {b.key: b for b in BUILTIN}


def template(b: Builtin) -> dict:
    """A built-in space as store values."""
    return {
        "key": b.key, "name": b.name, "description": b.description, "persona": b.persona,
        "modes": list(b.modes), "default_mode": b.modes[0],
        "rubric": [{"name": n, "description": d} for n, d in b.rubric],
        "focus_areas": list(b.focus_areas), "color": b.color, "context_label": b.context_label,
    }
