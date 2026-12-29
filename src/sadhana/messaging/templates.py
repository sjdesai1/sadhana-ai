"""Message wording. Short, plain, follow-up language: never sales language, never procedure names or codes in a
text (minimum necessary), always how to opt out. Language only picks the wording.

English and Spanish are written; other languages fall back to English until reviewed translations are added.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

STOP_SMS = {"en": "Reply STOP to opt out.", "es": "Responda ALTO para no recibir más mensajes."}
STOP_EMAIL = {"en": "Unsubscribe: {unsubscribe}", "es": "Cancelar suscripción: {unsubscribe}"}

TEMPLATES: dict[str, dict[str, str]] = {
    "recall": {
        "en": "Hi, this is {office}. You're due for your cleaning and checkup. Reply YES and we'll find a time.",
        "es": "Hola, le escribe {office}. Ya le toca su limpieza y revisión. Responda SÍ y le buscamos una cita.",
    },
    "win_back": {
        "en": "Hi, this is {office}. It's been a while since your last visit and we'd love to see you again. "
        "Reply YES and we'll find a time for a cleaning and checkup.",
        "es": "Hola, le escribe {office}. Hace tiempo que no nos visita y nos encantaría volver a verle. Responda SÍ "
        "y le buscamos una cita para su limpieza y revisión.",
    },
    "new_return": {
        "en": "Hi, this is {office}. Thanks again for choosing us for your first visit. We'd like to see you back: "
        "reply YES and we'll find a time for your next visit.",
        "es": "Hola, le escribe {office}. Gracias de nuevo por elegirnos para su primera visita. Nos gustaría verle "
        "de nuevo: responda SÍ y le buscamos una cita para su próxima visita.",
    },
    "lab_ready": {
        "en": "Hi, this is {office}. Your dental work is back from the lab and ready to be placed. "
        "Reply YES and we'll find a time.",
        "es": "Hola, le escribe {office}. Su trabajo dental ya llegó del laboratorio y está listo para colocarlo. "
        "Responda SÍ y le buscamos una cita.",
    },
    "balance": {
        "en": "Hi, this is {office}. There is a balance on your account with us. Reply or call the office and we'll "
        "help you settle it or set up a payment plan.",
        "es": "Hola, le escribe {office}. Tiene un saldo pendiente en su cuenta con nosotros. Responda o llame a la "
        "oficina y le ayudamos a pagarlo o a hacer un plan de pagos.",
    },
    "referral": {
        "en": "Thank you for being a patient of {office}. If you know anyone looking for a dentist, we'd be glad to "
        "see them: they can mention your name when they call.",
        "es": "Gracias por ser paciente de {office}. Si conoce a alguien que busca dentista, con gusto le atendemos: "
        "puede mencionar su nombre cuando llame.",
    },
    "referral_note": {
        "en": " If you know anyone looking for a dentist, they can mention your name when they call.",
        "es": " Si conoce a alguien que busca dentista, puede mencionar su nombre cuando llame.",
    },
    "review": {
        "en": "Thank you for visiting {office}. If you have a minute, a Google review helps others find us: {link}",
        "es": "Gracias por visitar {office}. Si tiene un minuto, una reseña en Google ayuda a otros a encontrarnos: "
        "{link}",
    },
    "slot_offer": {
        "en": "Hi, this is {office}. An opening came up on {day} at {time}. Reply YES to take it.",
        "es": "Hola, le escribe {office}. Se abrió un espacio el {day} a las {time}. Responda SÍ para tomarlo.",
    },
    "treatment": {
        "en": "Hi, this is {office}, following up on the care your dentist recommended at your last visit. "
        "Reply YES and we'll set up a time.",
        "es": "Hola, le escribe {office} para dar seguimiento al tratamiento que su dentista le recomendó en su "
        "última visita. Responda SÍ y le damos una cita.",
    },
    "confirm": {
        "en": "Hi, this is {office}. Please confirm your visit on {day} at {time}: reply C to confirm or R to "
        "reschedule.",
        "es": "Hola, le escribe {office}. Confirme su cita del {day} a las {time}: responda C para confirmar o R "
        "para cambiarla.",
    },
    "benefits_note": {
        "en": " Your insurance benefits for this plan year reset after {last_day}.",
        "es": " Sus beneficios de seguro de este año del plan se reinician después del {last_day}.",
    },
    "family_note": {
        "en": " It's at the same time as, or right next to, the visit already booked that day, so you can come in "
        "together.",
        "es": " Es a la misma hora o justo antes o después de la cita que ya tienen ese día, para que vengan juntos.",
    },
    "rebook_times": {
        "en": "Hi, this is {office}. We're sorry: we have to move your visit on {old_day} ({why}). Reply 1 for {opt1} "
        "or 2 for {opt2}, or call us for another time.",
        "es": "Hola, le escribe {office}. Lo sentimos: tenemos que cambiar su cita del {old_day} ({why}). Responda 1 "
        "para {opt1} o 2 para {opt2}, o llámenos para otro horario.",
    },
    "rebook_why_provider_out": {"en": "your provider is out that day", "es": "su proveedor no estará ese día"},
    "rebook_why_closure": {"en": "the office is closed that day", "es": "la oficina estará cerrada ese día"},
    "same_day_note": {
        "en": " It's next to your visit already booked that day, so the care your dentist recommended can be done in "
        "the same trip.",
        "es": " Es justo antes o después de su cita de ese día, para hacer el tratamiento que su dentista le recomendó "
        "en la misma visita.",
    },
    "new_benefits_note": {
        "en": " Your insurance benefits for the new plan year have started.",
        "es": " Sus beneficios de seguro del nuevo año del plan ya comenzaron.",
    },
    "refill": {
        "en": "Hi, this is {office}. An opening just came up on {day} at {time}. Reply YES to take it; the first "
        "reply gets it.",
        "es": "Hola, le escribe {office}. Se abrió un espacio el {day} a las {time}. Responda SÍ para tomarlo; se lo "
        "queda la primera respuesta.",
    },
    "refill_earlier": {
        "en": "Hi, this is {office}. An earlier time opened on {day} at {time}. Reply YES to move your visit up; the "
        "first reply gets it.",
        "es": "Hola, le escribe {office}. Se abrió un horario más temprano el {day} a las {time}. Responda SÍ para "
        "adelantar su cita; se lo queda la primera respuesta.",
    },
    "wait_offer": {
        "en": " Want an earlier time? Reply WAIT and we'll text you if one opens.",
        "es": " ¿Quiere una cita más pronto? Responda ESPERAR y le avisamos si se abre una.",
    },
    "waitlist_ack": {
        "en": "You're on the list for an earlier time. We'll text you if one opens.",
        "es": "Ya está en la lista para una cita más pronto. Le avisamos si se abre una.",
    },
    "waitlist_none": {
        "en": "Thanks! We don't see an upcoming visit to move up. The front desk will reach out.",
        "es": "¡Gracias! No vemos una cita próxima para adelantar. La recepción se comunicará con usted.",
    },
    "taken_waitlist": {
        "en": "Sorry, that time was just taken. You keep your current visit and stay on the list for an earlier one.",
        "es": "Lo sentimos, ese horario se acaba de tomar. Conserva su cita actual y sigue en la lista para una más "
        "pronto.",
    },
    "already_booked": {
        "en": "You're all set: you already have a time booked. See you then!",
        "es": "Todo listo: ya tiene una cita reservada. ¡Le esperamos!",
    },
    "moved": {
        "en": "Done! Your visit moved up to {day} at {time}. See you then!",
        "es": "¡Listo! Su cita se adelantó al {day} a las {time}. ¡Le esperamos!",
    },
    "booked": {
        "en": "You're booked for {day} at {time}. See you then!",
        "es": "Su cita quedó para el {day} a las {time}. ¡Le esperamos!",
    },
    "offer_times": {
        "en": "Great. We have {opt1} or {opt2}. Reply 1 or 2.",
        "es": "Perfecto. Tenemos {opt1} o {opt2}. Responda 1 o 2.",
    },
    "offer_one": {
        "en": "Great. We have {opt1}. Reply 1 to take it.",
        "es": "Perfecto. Tenemos {opt1}. Responda 1 para tomarlo.",
    },
    "reschedule_times": {
        "en": "No problem. We have {opt1} or {opt2}. Reply 1 or 2, or call us.",
        "es": "Con gusto. Tenemos {opt1} o {opt2}. Responda 1 o 2, o llámenos.",
    },
    "taken": {
        "en": "Sorry, that time was just taken. We have {opt1} or {opt2}. Reply 1 or 2.",
        "es": "Lo sentimos, ese espacio se acaba de tomar. Tenemos {opt1} o {opt2}. Responda 1 o 2.",
    },
    "confirmed": {
        "en": "Thanks, you're confirmed for {day} at {time}.",
        "es": "Gracias, su cita del {day} a las {time} está confirmada.",
    },
    "declined": {
        "en": "No problem. We're here whenever you're ready.",
        "es": "Con gusto. Aquí estamos cuando guste.",
    },
    "holding": {
        "en": "Thanks, someone from the office will get back to you shortly.",
        "es": "Gracias, alguien de la oficina le responderá pronto.",
    },
    "no_openings": {
        "en": "Thanks! The front desk will reach out with a time.",
        "es": "¡Gracias! La recepción le escribirá con un horario.",
    },
    "opt_out_ack": {
        "en": "{office}: You're unsubscribed and won't get more texts. Reply START to resubscribe.",
        "es": "{office}: Ya no recibirá más mensajes. Responda START para volver a suscribirse.",
    },
    "opt_in_ack": {
        "en": "{office}: You're subscribed to texts again. Reply STOP to opt out.",
        "es": "{office}: Volverá a recibir mensajes. Responda ALTO para no recibir más.",
    },
    "help": {
        "en": "{office}: Reply STOP to opt out. For anything else, call the office.",
        "es": "{office}: Responda ALTO para no recibir más mensajes. Para lo demás, llame a la oficina.",
    },
}

LANGUAGE_CODES = {"English": "en", "Spanish": "es"}
REPLIES = {"opt_out_ack", "opt_in_ack", "help", "booked", "offer_times", "offer_one", "reschedule_times", "taken",
           "confirmed", "declined", "holding", "no_openings", "waitlist_ack", "waitlist_none", "moved",
           "already_booked", "taken_waitlist"}  # fmt: skip


def language_code(language: str | None) -> str:
    return LANGUAGE_CODES.get(language or "", "en")


MONTHS_ES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def plan_last_day(reset: date | None, code: str) -> str:
    """The plan's last covered day, the day before it resets, in the patient's language: "Dec 31", "31 de diciembre".
    A plan with no reset date on file runs on the calendar year."""
    if reset is None:
        return "31 de diciembre" if code == "es" else "Dec 31"
    last = reset - timedelta(days=1)
    if code == "es":
        return f"{last.day} de {MONTHS_ES[last.month - 1]}"
    return last.strftime("%b %-d")


def referral_marks() -> list[str]:
    """Words that mark a message as carrying the referral ask, in every language (a review request can carry it)."""
    return [f"%{v.strip()[:40]}%" for v in TEMPLATES["referral_note"].values()]


def render(key: str, language: str | None, channel: str = "sms", **fields: Any) -> str:
    """The message for one purpose in the patient's language, with the opt-out line for the channel."""
    code = language_code(language)
    body = TEMPLATES[key].get(code, TEMPLATES[key]["en"]).format(**fields)
    if fields.get("benefits_expiring") and key in ("treatment", "slot_offer", "recall"):
        body += TEMPLATES["benefits_note"][code].format(last_day=plan_last_day(fields.get("benefits_reset"), code))
    if fields.get("family") and key == "slot_offer":
        body += TEMPLATES["family_note"][code]
    if fields.get("same_day") and key == "slot_offer":
        body += TEMPLATES["same_day_note"][code]
    if fields.get("wait") and key == "booked":
        body += TEMPLATES["wait_offer"][code]
    if fields.get("new_benefits") and key == "treatment":
        body += TEMPLATES["new_benefits_note"][code]
    if fields.get("referral") and key == "review":
        body += TEMPLATES["referral_note"][code]
    if key in REPLIES:
        return body
    if channel == "sms":
        return f"{body} {STOP_SMS[code]}"
    return f"{body}\n\n{STOP_EMAIL[code].format(unsubscribe=fields.get('unsubscribe', '{unsubscribe_link}'))}"
