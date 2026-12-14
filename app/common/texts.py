from .contracts import FixedKind, Language

FIXED_TEXTS: dict[FixedKind, dict[Language, str]] = {
    "refusal": {
        "pt": "Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet e ajudar com a sua própria conta.",
        "en": "I can't help with this request. I can answer questions about Getnet products and services and help with your own account.",
        "es": "No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet y ayudarte con tu propia cuenta.",
    },
    "redirect": {
        "pt": "Não posso ajudar com este pedido. Posso responder a perguntas sobre produtos e serviços da Getnet, ajudar com a sua própria conta e consultar informações gerais, como clima ou câmbio.",
        "en": "I can't help with this request. I can answer questions about Getnet products and services, help with your own account and look up general information such as weather or exchange rates.",
        "es": "No puedo ayudar con esta solicitud. Puedo responder preguntas sobre los productos y servicios de Getnet, ayudarte con tu propia cuenta y consultar información general, como el clima o el tipo de cambio.",
    },
    "unconfirmed": {
        "pt": "Não consegui confirmar esta resposta com as informações que tenho, e prefiro não passar uma informação errada. Se quiser, posso transferir você para um atendente humano.",
        "en": "I could not confirm this answer with the information I have, so I prefer not to give you a wrong one. I can transfer you to a human attendant if you want.",
        "es": "No pude confirmar esta respuesta con la información que tengo, y prefiero no darte una información equivocada. Si quieres, puedo transferirte a un agente humano.",
    },
    "handoff_offer": {
        "pt": "Se quiser falar com um atendente humano, peça para eu transferir você.",
        "en": "If you would like to speak to a human attendant, ask me to transfer you.",
        "es": "Si quieres hablar con un agente humano, pídeme que te transfiera.",
    },
    "clarify": {
        "pt": "Pode dizer com outras palavras o que você precisa?",
        "en": "Could you tell me in other words what you need?",
        "es": "¿Puedes decirme con otras palabras qué necesitas?",
    },
    "partial_answer": {
        "pt": "Não consegui responder a uma parte da sua pergunta.",
        "en": "I could not answer part of your question.",
        "es": "No pude responder a una parte de tu pregunta.",
    },
    "handoff_opened": {
        "pt": "Um atendente humano vai continuar esta conversa. Seu protocolo é {ticket_id}. Suas próximas mensagens vão para o atendente. Se nenhum atendente responder em {hours} horas, o protocolo expira e o assistente volta a responder às suas mensagens.",
        "en": "A human attendant will continue this conversation. Your protocol is {ticket_id}. Your next messages go to the attendant. If no attendant answers within {hours} hours, the request expires and the assistant answers your messages again.",
        "es": "Un agente humano continuará esta conversación. Tu protocolo es {ticket_id}. Tus próximos mensajes irán al agente. Si ningún agente responde en {hours} horas, el protocolo expira y el asistente vuelve a responder tus mensajes.",
    },
    "handoff_ack": {
        "pt": "Sua mensagem foi entregue ao atendente humano. Para encerrar o atendimento humano, diga “Quero voltar ao assistente”.",
        "en": "Your message was delivered to the human attendant. To end human support, say “Send me back to the bot”.",
        "es": "Tu mensaje fue entregado al agente humano. Para terminar la atención humana, di “Quiero volver al asistente”.",
    },
    "handoff_closed": {
        "pt": "O atendimento humano do protocolo {ticket_id} foi encerrado. O assistente voltou a responder às suas mensagens.",
        "en": "The human service of protocol {ticket_id} has ended. The assistant answers your messages again.",
        "es": "La atención humana del protocolo {ticket_id} ha terminado. El asistente vuelve a responder tus mensajes.",
    },
    "ticket_expired": {
        "pt": "O protocolo {ticket_id} expirou, porque nenhum atendente escreveu nas últimas {hours} horas. O assistente voltou a responder às suas mensagens. Se ainda precisar, peça um atendente humano.",
        "en": "Your request {ticket_id} for a human attendant expired, because no attendant wrote in the last {hours} hours. The assistant answers your messages again. Ask for a human attendant if you still need one.",
        "es": "Tu protocolo {ticket_id} para un agente humano expiró, porque ningún agente escribió en las últimas {hours} horas. El asistente vuelve a responder tus mensajes. Pide un agente humano si aún lo necesitas.",
    },
    "action_proposed": {
        "pt": "Você confirma o pedido de visita técnica? Responda sim para confirmar ou não para cancelar. Nada é agendado antes da sua confirmação, e esta proposta expira em {minutes} minutos.",
        "en": "Do you confirm the request for a technical visit? Reply yes to confirm or no to cancel. Nothing is scheduled before your confirmation, and this proposal expires in {minutes} minutes.",
        "es": "¿Confirmas la solicitud de visita técnica? Responde sí para confirmar o no para cancelar. Nada se agenda antes de tu confirmación, y esta propuesta expira en {minutes} minutos.",
    },
    "action_done": {
        "pt": "Seu pedido de visita técnica foi registrado. Seu protocolo é {protocol}.",
        "en": "Your request for a technical visit was registered. Your protocol is {protocol}.",
        "es": "Tu solicitud de visita técnica fue registrada. Tu protocolo es {protocol}.",
    },
    "action_declined": {
        "pt": "O pedido de visita técnica foi cancelado. Nada foi agendado.",
        "en": "The request for a technical visit was cancelled. Nothing was scheduled.",
        "es": "La solicitud de visita técnica fue cancelada. No se agendó nada.",
    },
    "action_expired": {
        "pt": "A proposta de visita técnica expirou, então nada foi agendado. Peça de novo se ainda precisar da visita.",
        "en": "The proposal of a technical visit expired, so nothing was scheduled. Ask again if you still need the visit.",
        "es": "La propuesta de visita técnica expiró, así que no se agendó nada. Pídela de nuevo si aún necesitas la visita.",
    },
}
