"""Local, read-only question matching. No model, API, or network access."""
import re


def intent(question):
    words = set(re.findall(r'[a-z]+|[\u0900-\u097f]+', question.casefold()))
    if words & {'stock','inventory','restock','स्टॉक','माल'}:
        return 'stock'
    if words & {'close','closing','shift','till','शिफ्ट','बंद'}:
        return 'closing'
    if words & {'sale','sales','bikri','billing','report','sold','बिक्री','सेल','रिपोर्ट'}:
        if words & {'week','month','year','hafte','mahine','saal','सप्ताह','महीने','साल'} or re.search(r'\d',question):
            return None
        return 'yesterday' if words & {'yesterday','kal','कल'} else 'today'
    if words & {'cash','कैश'}:
        return 'closing'
    return None
