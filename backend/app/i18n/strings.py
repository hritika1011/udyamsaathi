"""Fixed bot messages in Kannada, Hindi and English.

These were machine-written. Ask a native Kannada and Hindi speaker to check them.
"""

from typing import Optional

LANGUAGES = ("kn", "hi", "en")
DEFAULT_LANGUAGE = "en"

# Language-choice buttons: id → (button title, language code)
LANGUAGE_BUTTONS = {
    "lang_kn": ("ಕನ್ನಡ", "kn"),
    "lang_hi": ("हिंदी", "hi"),
    "lang_en": ("English", "en"),
}

# Typing one of these words (in any language) shows the language buttons again.
CHANGE_LANGUAGE_WORDS = {"language", "lang", "bhasha", "bhaasha", "ಭಾಷೆ", "भाषा"}

STRINGS: dict[str, dict[str, str]] = {
    # Shown before a language is chosen, so it's in all three languages.
    "choose_language": {
        "all": (
            "ನಮಸ್ಕಾರ! नमस्ते! Hello! 🙏\n"
            "ನಾನು ಉದ್ಯಮಸಾಥಿ, ನಿಮ್ಮ ವ್ಯಾಪಾರದ ಸಹಾಯಕಿ.\n"
            "मैं उद्यमसाथी हूँ, आपके व्यापार की साथी।\n"
            "I'm UdyamSaathi, your business helper.\n\n"
            "ನಿಮ್ಮ ಭಾಷೆ ಆಯ್ಕೆ ಮಾಡಿ · अपनी भाषा चुनें · Choose your language"
        ),
    },
    "language_set": {
        "kn": "ಸರಿ! ಈಗ ನಾವು ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡೋಣ. ಭಾಷೆ ಬದಲಾಯಿಸಲು \"ಭಾಷೆ\" ಎಂದು ಕಳುಹಿಸಿ.",
        "hi": "ठीक है! अब हम हिंदी में बात करेंगे। भाषा बदलने के लिए \"भाषा\" लिखकर भेजें।",
        "en": "Great! We'll talk in English. To change the language, send \"language\".",
    },
    # Sent right after she picks a language. It asks for everything the plan needs
    # (profile/service.py REQUIRED_FIELDS) at once: fewer turns for her, fewer AI requests.
    "welcome_question": {
        "kn": (
            "ನಿಮ್ಮ ವ್ಯಾಪಾರದ ಬಗ್ಗೆ ಒಂದೇ ಸಲ ಹೇಳಿ:\n"
            "1. ನೀವು ಏನು ತಯಾರಿಸುತ್ತೀರಿ ಅಥವಾ ಮಾರುತ್ತೀರಿ?\n"
            "2. ಎಲ್ಲಿದ್ದೀರಿ? ರಾಜ್ಯ, ಜಿಲ್ಲೆ, ಹಳ್ಳಿ ಅಥವಾ ನಗರ\n"
            "3. ಎಲ್ಲಿ ಮಾರುತ್ತೀರಿ? ಬೇರೆ ರಾಜ್ಯಗಳಲ್ಲೂ ಮಾರುತ್ತೀರಾ?\n"
            "4. ತಿಂಗಳಿಗೆ ಸುಮಾರು ಎಷ್ಟು ರೂಪಾಯಿ ಮಾರಾಟ?\n"
            "5. ಮುಂದೆ ಏನು ಬೇಕು? ಆನ್‌ಲೈನ್ ಮಾರಾಟ, ಸಾಲ, ಹೆಚ್ಚು ಉತ್ಪಾದನೆ\n"
            "6. ಆಧಾರ್, ಪ್ಯಾನ್ ಮತ್ತು ಬ್ಯಾಂಕ್ ಖಾತೆ ಇದೆಯೇ? (ಸಂಖ್ಯೆ ಹೇಳಬೇಡಿ)\n\n"
            "ಏನಾದರೂ ಬಿಟ್ಟುಹೋದರೆ ಪರವಾಗಿಲ್ಲ, ನಾನು ಕೇಳುತ್ತೇನೆ."
        ),
        "hi": (
            "अपने काम के बारे में एक ही बार में बताइए:\n"
            "1. आप क्या बनाती या बेचती हैं?\n"
            "2. कहाँ रहती हैं? राज्य, ज़िला, गाँव या शहर\n"
            "3. कहाँ बेचती हैं? क्या दूसरे राज्यों में भी?\n"
            "4. महीने में लगभग कितने रुपये की बिक्री होती है?\n"
            "5. आगे क्या चाहती हैं? ऑनलाइन बेचना, लोन, ज़्यादा उत्पादन\n"
            "6. क्या आधार, पैन और बैंक खाता है? (नंबर न बताएँ)\n\n"
            "कुछ छूट जाए तो कोई बात नहीं, मैं पूछ लूँगी।"
        ),
        "en": (
            "Tell me about your business, all in one go:\n"
            "1. What do you make or sell?\n"
            "2. Where do you live? State, district, village or city\n"
            "3. Where do you sell? In other states too?\n"
            "4. About how many rupees of sales a month?\n"
            "5. What do you want next? Sell online, a loan, make more\n"
            "6. Do you have Aadhaar, PAN and a bank account? (Don't tell me the numbers)\n\n"
            "If you miss something, that's fine. I'll ask."
        ),
    },
    # The voice note was empty, too noisy, or not speech.
    "voice_not_heard": {
        "kn": "🎤 ಕ್ಷಮಿಸಿ, ನಿಮ್ಮ ಧ್ವನಿ ಸಂದೇಶ ಸರಿಯಾಗಿ ಕೇಳಿಸಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೊಮ್ಮೆ ಹೇಳಿ, ಅಥವಾ ಟೈಪ್ ಮಾಡಿ.",
        "hi": "🎤 माफ़ कीजिए, आपका वॉइस मैसेज ठीक से सुनाई नहीं दिया। कृपया फिर से बोलें, या लिखकर भेजें।",
        "en": "🎤 Sorry, I couldn't hear your voice note clearly. Please say it again, or type it.",
    },
    # The AI is busy (rate limit) or not set up.
    "llm_busy": {
        "kn": "ಕ್ಷಮಿಸಿ, ನಾನು ಈಗ ಸ್ವಲ್ಪ ಬ್ಯುಸಿ ಇದ್ದೇನೆ. ಒಂದು ನಿಮಿಷದ ನಂತರ ಮತ್ತೆ ಕಳುಹಿಸಿ.",
        "hi": "माफ़ कीजिए, मैं अभी थोड़ी व्यस्त हूँ। एक मिनट बाद फिर से भेजें।",
        "en": "Sorry, I'm a little busy right now. Please send it again in a minute.",
    },
    # Default label of the button that opens a list.
    "choose": {
        "kn": "ಆಯ್ಕೆ ಮಾಡಿ",
        "hi": "चुनें",
        "en": "Choose",
    },
    "unsupported": {
        "kn": "ಕ್ಷಮಿಸಿ, ದಯವಿಟ್ಟು ಧ್ವನಿ ಸಂದೇಶ, ಸಂದೇಶ ಅಥವಾ ಫೋಟೋ ಕಳುಹಿಸಿ.",
        "hi": "माफ़ कीजिए, कृपया वॉइस मैसेज, टेक्स्ट या फ़ोटो भेजें।",
        "en": "Sorry, please send a voice note, a text message or a photo.",
    },
    # Phase 10: she sent several messages while the bot was still answering.
    "still_working": {
        "kn": "⏳ ನಿಮ್ಮ ಹಿಂದಿನ ಸಂದೇಶಕ್ಕೆ ಉತ್ತರ ತಯಾರಾಗುತ್ತಿದೆ. ದಯವಿಟ್ಟು ಉತ್ತರ ಬಂದ ನಂತರ ಮುಂದಿನದನ್ನು ಕಳುಹಿಸಿ.",
        "hi": "⏳ मैं आपके पिछले मैसेज का जवाब तैयार कर रही हूँ। कृपया जवाब आने के बाद अगला मैसेज भेजें।",
        "en": "⏳ I'm still working on your last message. Please send the next one after my reply.",
    },
    "took_too_long": {
        "kn": "ಕ್ಷಮಿಸಿ, ಉತ್ತರ ತಯಾರಿಸಲು ತುಂಬಾ ಸಮಯ ಹಿಡಿಯಿತು. ದಯವಿಟ್ಟು ಮತ್ತೊಮ್ಮೆ ಕಳುಹಿಸಿ.",
        "hi": "माफ़ कीजिए, जवाब तैयार करने में बहुत समय लग गया। कृपया फिर से भेजें।",
        "en": "Sorry, that took too long. Please send it again.",
    },
    "try_again": {
        "kn": "ಕ್ಷಮಿಸಿ, ಏನೋ ತಪ್ಪಾಗಿದೆ. ದಯವಿಟ್ಟು ಮತ್ತೊಮ್ಮೆ ಪ್ರಯತ್ನಿಸಿ.",
        "hi": "माफ़ कीजिए, कुछ गड़बड़ हो गई। कृपया फिर से कोशिश करें।",
        "en": "Sorry, something went wrong. Please try again.",
    },
    # ---- roadmap (Phase 4)
    "roadmap_body": {
        "kn": "📋 ನಿಮ್ಮ ಹಂತಗಳ ಯೋಜನೆ: {total} ರಲ್ಲಿ {done} ಹಂತ ಮುಗಿದಿದೆ ({pct}%).\nಮುಂದಿನ ಹಂತಗಳನ್ನು ನೋಡಲು ಕೆಳಗೆ ಒತ್ತಿ.",
        "hi": "📋 आपकी योजना: {total} में से {done} कदम पूरे ({pct}%).\nअगले कदम देखने के लिए नीचे दबाएँ।",
        "en": "📋 Your roadmap: {done} of {total} steps done ({pct}%).\nTap below to see your next steps.",
    },
    "roadmap_button": {"kn": "ಹಂತಗಳನ್ನು ನೋಡಿ", "hi": "कदम देखें", "en": "See steps"},
    "stage_establish": {"kn": "ಆರಂಭ", "hi": "शुरुआत", "en": "Start"},
    "stage_comply": {"kn": "ನಿಯಮಗಳು", "hi": "नियम", "en": "Rules"},
    "stage_sell": {"kn": "ಮಾರಾಟ", "hi": "बिक्री", "en": "Sell"},
    "stage_grow": {"kn": "ಬೆಳವಣಿಗೆ", "hi": "विकास", "en": "Grow"},
    "status_todo": {"kn": "ಮಾಡಬೇಕು", "hi": "करना है", "en": "To do"},
    "status_in_progress": {"kn": "ನಡೆಯುತ್ತಿದೆ", "hi": "चल रहा है", "en": "In progress"},
    "status_done": {"kn": "ಮುಗಿದಿದೆ", "hi": "पूरा", "en": "Done"},
    "status_skipped": {"kn": "ಬಿಟ್ಟಿದೆ", "hi": "छोड़ा", "en": "Skipped"},
    # Documents a step needs (keys used in rules/requirements.yaml `docs_needed`).
    "doc_aadhaar": {"kn": "ಆಧಾರ್ ಕಾರ್ಡ್", "hi": "आधार कार्ड", "en": "Aadhaar card"},
    "doc_pan": {"kn": "ಪ್ಯಾನ್ ಕಾರ್ಡ್", "hi": "पैन कार्ड", "en": "PAN card"},
    "doc_photo": {"kn": "ಪಾಸ್‌ಪೋರ್ಟ್ ಗಾತ್ರದ ಫೋಟೋ", "hi": "पासपोर्ट साइज़ फ़ोटो",
                  "en": "Passport-size photo"},
    "doc_id_proof": {"kn": "ಗುರುತಿನ ಪುರಾವೆ", "hi": "पहचान पत्र", "en": "ID proof"},
    "doc_address_proof": {"kn": "ವಿಳಾಸದ ಪುರಾವೆ", "hi": "पते का प्रमाण", "en": "Address proof"},
    "doc_mobile_linked_to_aadhaar": {
        "kn": "ಆಧಾರ್‌ಗೆ ಜೋಡಿಸಿದ ಮೊಬೈಲ್ (OTPಗಾಗಿ)",
        "hi": "आधार से जुड़ा मोबाइल (OTP के लिए)",
        "en": "Mobile number linked to Aadhaar (for OTP)",
    },
    "doc_bank_details": {"kn": "ಬ್ಯಾಂಕ್ ಖಾತೆ ಮತ್ತು IFSC", "hi": "बैंक खाता और IFSC",
                         "en": "Bank account number and IFSC"},
    "doc_business_address": {"kn": "ವ್ಯಾಪಾರದ ವಿಳಾಸ", "hi": "व्यापार का पता",
                             "en": "Business address"},
    "doc_product_list": {"kn": "ನಿಮ್ಮ ಉತ್ಪನ್ನಗಳ ಪಟ್ಟಿ", "hi": "आपके सामान की सूची",
                         "en": "List of your products"},
    "doc_project_report": {"kn": "ಯೋಜನಾ ವರದಿ (ವೆಚ್ಚ ಮತ್ತು ಆದಾಯದ ಲೆಕ್ಕ)",
                           "hi": "प्रोजेक्ट रिपोर्ट (लागत और कमाई का हिसाब)",
                           "en": "Project report (costs and expected earnings)"},
    "doc_income_certificate": {"kn": "ತಹಶೀಲ್ದಾರರ ಆದಾಯ ಪ್ರಮಾಣಪತ್ರ",
                               "hi": "तहसीलदार का आय प्रमाण पत्र",
                               "en": "Income certificate from the Tahsildar"},

    # Captions on the product label (Phase 6). The English one is always printed; her
    # language is added next to it.
    "label_ingredients": {"kn": "ಪದಾರ್ಥಗಳು", "hi": "सामग्री", "en": "Ingredients"},
    "label_net_quantity": {"kn": "ನಿವ್ವಳ ಪ್ರಮಾಣ", "hi": "शुद्ध मात्रा", "en": "Net quantity"},
    "label_mrp": {"kn": "ಗರಿಷ್ಠ ಮಾರಾಟ ಬೆಲೆ (ಎಲ್ಲಾ ತೆರಿಗೆ ಸೇರಿ)",
                  "hi": "अधिकतम खुदरा मूल्य (सभी करों सहित)",
                  "en": "MRP (incl. of all taxes)"},
    "label_mfg_date": {"kn": "ತಯಾರಿಕೆ / ಪ್ಯಾಕ್ ದಿನಾಂಕ", "hi": "निर्माण / पैकिंग तिथि",
                       "en": "Mfd. / Packed on"},
    "label_best_before": {"kn": "ಇದರೊಳಗೆ ಬಳಸಿ", "hi": "इससे पहले उपयोग करें",
                          "en": "Best before"},
    "label_fssai": {"kn": "FSSAI ಪರವಾನಗಿ ಸಂಖ್ಯೆ", "hi": "FSSAI लाइसेंस नं.",
                    "en": "FSSAI Lic. No."},
    "label_manufacturer": {"kn": "ತಯಾರಕರು ಮತ್ತು ಪ್ಯಾಕರ್", "hi": "निर्माता और पैकर",
                           "en": "Manufactured & packed by"},
    "label_customer_care": {"kn": "ಗ್ರಾಹಕ ಸೇವೆ", "hi": "ग्राहक सेवा", "en": "Customer care"},
    "label_allergens": {"kn": "ಅಲರ್ಜಿ ಮಾಹಿತಿ", "hi": "एलर्जी जानकारी",
                        "en": "Allergen information"},
    "label_nutrition": {"kn": "ಪೋಷಕಾಂಶ ಮಾಹಿತಿ", "hi": "पोषण जानकारी",
                        "en": "Nutrition information"},
    "label_storage": {"kn": "ಸಂಗ್ರಹಣೆ", "hi": "भंडारण", "en": "Storage"},
    "label_veg": {"kn": "ಸಸ್ಯಾಹಾರಿ", "hi": "शाकाहारी", "en": "Veg"},
    "label_nonveg": {"kn": "ಮಾಂಸಾಹಾರಿ", "hi": "मांसाहारी", "en": "Non-veg"},
    "label_draft": {"kn": "ಕರಡು — ಮುದ್ರಿಸುವ ಮೊದಲು ಪರಿಶೀಲಿಸಿ",
                    "hi": "ड्राफ़्ट — छापने से पहले जाँच लें",
                    "en": "Draft — verify before printing"},
    "label_image_caption": {
        "kn": "ನಿಮ್ಮ ಲೇಬಲ್ ಕರಡು. ಮುದ್ರಿಸುವ ಮೊದಲು ಪ್ರತಿ ವಿವರವನ್ನು ಪರಿಶೀಲಿಸಿ.",
        "hi": "आपके लेबल का ड्राफ़्ट। छापने से पहले हर जानकारी जाँच लें।",
        "en": "Your draft label. Check every detail before printing.",
    },
    "label_pdf_caption": {
        "kn": "ಮುದ್ರಣಕ್ಕಾಗಿ PDF (ಕರಡು)",
        "hi": "छपाई के लिए PDF (ड्राफ़्ट)",
        "en": "PDF for printing (draft)",
    },
    # ---- datasheets (Phase 7)
    "datasheet_heading": {"kn": "ಅರ್ಜಿ ತುಂಬಲು ಡೇಟಾಶೀಟ್", "hi": "फ़ॉर्म भरने के लिए डेटाशीट",
                          "en": "Datasheet for filling in the form"},
    "datasheet_intro": {
        "kn": "ಪೋರ್ಟಲ್‌ನಲ್ಲಿ ನೀವು ನೋಡುವ ಪ್ರತಿ ಸ್ಥಳ, ನೀವು ಹೇಳಿದ ವಿವರಗಳಿಂದ ತುಂಬಿದ ಮೌಲ್ಯ, ಅಥವಾ ನಿಮಗೆ ಏನು ಬೇಕು. ಸಲ್ಲಿಸುವ ಮೊದಲು ಪ್ರತಿಯೊಂದನ್ನೂ ಪರಿಶೀಲಿಸಿ.",
        "hi": "पोर्टल पर दिखने वाला हर खाना, आपकी बताई जानकारी से भरा मान, या आपको क्या चाहिए। सबमिट करने से पहले हर चीज़ जाँच लें।",
        "en": "Each box you will see on the portal, with the value from what you told me, or what you will need. Check everything before you submit.",
    },
    "datasheet_col_field": {"kn": "ಸ್ಥಳ", "hi": "खाना", "en": "Field"},
    "datasheet_col_value": {"kn": "ಏನು ತುಂಬಬೇಕು", "hi": "क्या भरें", "en": "What to fill"},
    "datasheet_col_tip": {"kn": "ಸಲಹೆ", "hi": "सुझाव", "en": "Tip"},
    "datasheet_private": {
        "kn": "ಪೋರ್ಟಲ್‌ನಲ್ಲಿ ನೀವೇ ಟೈಪ್ ಮಾಡಿ. ಈ ಸಂಖ್ಯೆಯನ್ನು ಚಾಟ್‌ನಲ್ಲಿ ಯಾರಿಗೂ ಕಳುಹಿಸಬೇಡಿ.",
        "hi": "पोर्टल पर खुद टाइप करें। यह नंबर चैट में किसी को न भेजें।",
        "en": "Type it yourself on the portal. Never share this number in a chat.",
    },
    "datasheet_you_need": {"kn": "ನಿಮಗೆ ಬೇಕು:", "hi": "आपको चाहिए:", "en": "You will need:"},
    "datasheet_docs_heading": {"kn": "ಈ ದಾಖಲೆಗಳನ್ನು ಸಿದ್ಧವಾಗಿಡಿ", "hi": "ये दस्तावेज़ तैयार रखें",
                               "en": "Keep these ready"},
    "datasheet_steps_only": {"kn": "ಹಂತಗಳು", "hi": "कदम", "en": "Steps"},
    "datasheet_steps_heading": {"kn": "{title}: ಹೇಗೆ ಅರ್ಜಿ ಹಾಕುವುದು",
                                "hi": "{title}: आवेदन कैसे करें",
                                "en": "{title}: how to apply"},
    "datasheet_you_submit": {
        "kn": "ಅರ್ಜಿಯನ್ನು ಅಧಿಕೃತ ಪೋರ್ಟಲ್‌ನಲ್ಲಿ ನೀವೇ ತುಂಬಿ ಸಲ್ಲಿಸುತ್ತೀರಿ. ಉದ್ಯಮಸಾಥಿ ನಿಮ್ಮ ಪರವಾಗಿ ಲಾಗಿನ್ ಅಥವಾ ಸಲ್ಲಿಕೆ ಮಾಡುವುದಿಲ್ಲ.",
        "hi": "फ़ॉर्म आप खुद आधिकारिक पोर्टल पर भरकर सबमिट करती हैं। उद्यमसाथी आपकी जगह लॉगिन या सबमिट नहीं करती।",
        "en": "You fill in and submit the form yourself on the official portal. UdyamSaathi never logs in or submits for you.",
    },
    "datasheet_unverified": {
        "kn": "ಈ ಮಾಹಿತಿಯನ್ನು ನಮ್ಮ ತಂಡ ಇನ್ನೂ ಪರಿಶೀಲಿಸಿಲ್ಲ. ದಯವಿಟ್ಟು ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್‌ನಲ್ಲಿ ಖಚಿತಪಡಿಸಿಕೊಳ್ಳಿ.",
        "hi": "यह जानकारी हमारी टीम ने अभी जाँची नहीं है। कृपया आधिकारिक वेबसाइट पर पक्का कर लें।",
        "en": "Our team hasn't checked this yet. Please confirm on the official website.",
    },
    "datasheet_source": {"kn": "ಮೂಲ: {title} ({url})", "hi": "स्रोत: {title} ({url})",
                         "en": "Source: {title} ({url})"},
    "datasheet_made_on": {"kn": "ಉದ್ಯಮಸಾಥಿ ತಯಾರಿಸಿದ್ದು, {date}", "hi": "उद्यमसाथी द्वारा बनाया गया, {date}",
                          "en": "Made by UdyamSaathi on {date}"},
    "datasheet_caption": {
        "kn": "{title} ಡೇಟಾಶೀಟ್: ಪೋರ್ಟಲ್ ತುಂಬುವಾಗ ಇದನ್ನು ತೆರೆದಿಡಿ.",
        "hi": "{title} डेटाशीट: पोर्टल भरते समय इसे खुला रखें।",
        "en": "{title} datasheet: keep it open while you fill in the portal.",
    },
    "listing_heading": {
        "kn": "🛒 ನಿಮ್ಮ ಆನ್‌ಲೈನ್ ಪಟ್ಟಿ ({marketplace})",
        "hi": "🛒 आपकी ऑनलाइन लिस्टिंग ({marketplace})",
        "en": "🛒 Your online listing ({marketplace})",
    },
    # Journey web page (Phase 8). The API sends these to the page as `ui`.
    "journey_link_message": {
        "kn": "🗺️ ನಿಮ್ಮ ವ್ಯಾಪಾರ ಪ್ರಯಾಣದ ಪುಟ: {link}\nಈ ಲಿಂಕ್ ನಿಮಗೆ ಮಾತ್ರ. ಬೇರೆಯವರಿಗೆ ಕಳುಹಿಸಬೇಡಿ.",
        "hi": "🗺️ आपकी व्यापार यात्रा का पेज: {link}\nयह लिंक सिर्फ़ आपके लिए है। इसे किसी और को न भेजें।",
        "en": "🗺️ Your business journey page: {link}\nThis link is just for you. Please don't share it.",
    },
    "journey_title": {"kn": "ನನ್ನ ವ್ಯಾಪಾರ ಪ್ರಯಾಣ", "hi": "मेरी व्यापार यात्रा",
                      "en": "My business journey"},
    "journey_progress": {"kn": "{total} ರಲ್ಲಿ {done} ಹಂತಗಳು ಮುಗಿದಿವೆ",
                         "hi": "{total} में से {done} कदम पूरे",
                         "en": "{done} of {total} steps done"},
    "journey_next": {"kn": "ಮುಂದಿನ ಹಂತ", "hi": "अगला कदम", "en": "Next step"},
    "journey_all_done": {"kn": "ಎಲ್ಲಾ ಹಂತಗಳು ಮುಗಿದಿವೆ! 🎉", "hi": "सारे कदम पूरे! 🎉",
                         "en": "All steps done! 🎉"},
    "journey_not_ready": {
        "kn": "ನಿಮ್ಮ ಯೋಜನೆ ಇನ್ನೂ ಸಿದ್ಧವಾಗಿಲ್ಲ. ಚಾಟ್‌ನಲ್ಲಿ ಕೆಲವು ಪ್ರಶ್ನೆಗಳಿಗೆ ಉತ್ತರಿಸಿ.",
        "hi": "आपकी योजना अभी तैयार नहीं है। चैट में कुछ सवालों के जवाब दें।",
        "en": "Your plan isn't ready yet. Answer a few questions in the chat.",
    },
    "journey_no_steps": {"kn": "ಈ ಹಂತದಲ್ಲಿ ನಿಮಗೆ ಏನೂ ಇಲ್ಲ.", "hi": "इस चरण में आपके लिए कुछ नहीं।",
                         "en": "Nothing for you in this stage."},
    "journey_legal": {"kn": "ಕಾನೂನು ಪ್ರಕಾರ ಬೇಕು", "hi": "क़ानूनी रूप से ज़रूरी",
                      "en": "Required by law"},
    "journey_practice": {"kn": "ಒಳ್ಳೆಯ ಅಭ್ಯಾಸ (ಕಾನೂನು ಅಲ್ಲ)", "hi": "अच्छी आदत (क़ानून नहीं)",
                         "en": "Good practice (not a law)"},
    "journey_docs": {"kn": "ಸಿದ್ಧವಾಗಿಡಿ", "hi": "तैयार रखें", "en": "Keep ready"},
    "journey_due": {"kn": "ಕೊನೆಯ ದಿನಾಂಕ", "hi": "आख़िरी तारीख़", "en": "Due by"},
    "journey_portal": {"kn": "ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್ ತೆರೆಯಿರಿ", "hi": "आधिकारिक वेबसाइट खोलें",
                       "en": "Open the official website"},
    "journey_datasheet": {"kn": "ಫಾರ್ಮ್ ಡೇಟಾಶೀಟ್ (PDF)", "hi": "फ़ॉर्म डेटाशीट (PDF)",
                          "en": "Form datasheet (PDF)"},
    "journey_source": {"kn": "ಮೂಲ", "hi": "स्रोत", "en": "Source"},
    "journey_unverified": {
        "kn": "⚠️ ನಮ್ಮ ತಂಡ ಇದನ್ನು ಇನ್ನೂ ಪರಿಶೀಲಿಸಿಲ್ಲ. ಅರ್ಜಿ ಹಾಕುವ ಮೊದಲು ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್‌ನಲ್ಲಿ ಖಚಿತಪಡಿಸಿಕೊಳ್ಳಿ.",
        "hi": "⚠️ हमारी टीम ने इसे अभी नहीं जाँचा है। आवेदन से पहले आधिकारिक वेबसाइट पर पक्का कर लें।",
        "en": "⚠️ Our team hasn't checked this yet. Please confirm on the official website before applying.",
    },
    "journey_you_submit": {
        "kn": "ಅರ್ಜಿಯನ್ನು ನೀವೇ ಅಧಿಕೃತ ವೆಬ್‌ಸೈಟ್‌ನಲ್ಲಿ ಸಲ್ಲಿಸುತ್ತೀರಿ. ಉದ್ಯಮಸಾಥಿ ನಿಮ್ಮ ಪರವಾಗಿ ಲಾಗಿನ್ ಅಥವಾ ಸಲ್ಲಿಕೆ ಮಾಡುವುದಿಲ್ಲ.",
        "hi": "आवेदन आप खुद आधिकारिक वेबसाइट पर करती हैं। उद्यमसाथी आपकी जगह लॉगिन या सबमिट नहीं करती।",
        "en": "You apply on the official website yourself. UdyamSaathi never logs in or submits for you.",
    },
    "journey_documents": {"kn": "ನನ್ನ ದಾಖಲೆಗಳು", "hi": "मेरे दस्तावेज़", "en": "My documents"},
    "journey_no_documents": {
        "kn": "ಇನ್ನೂ ಯಾವುದೇ ದಾಖಲೆ ಇಲ್ಲ. ಲೇಬಲ್ ಮತ್ತು ಡೇಟಾಶೀಟ್‌ಗಳು ಇಲ್ಲಿ ಬರುತ್ತವೆ.",
        "hi": "अभी कोई दस्तावेज़ नहीं। लेबल और डेटाशीट यहाँ दिखेंगे।",
        "en": "No documents yet. Your labels and datasheets will appear here.",
    },
    "journey_reminder": {"kn": "ಮುಂದಿನ ಕೊನೆಯ ದಿನಾಂಕ", "hi": "अगली आख़िरी तारीख़",
                         "en": "Coming up"},
    "journey_continue": {"kn": "WhatsApp ನಲ್ಲಿ ಮುಂದುವರಿಸಿ", "hi": "WhatsApp पर आगे बढ़ें",
                         "en": "Continue on WhatsApp"},
    # Titles in "My documents"
    "saved_datasheet": {"kn": "{title}: ಡೇಟಾಶೀಟ್", "hi": "{title}: डेटाशीट", "en": "{title}: datasheet"},
    "saved_label": {"kn": "ಲೇಬಲ್: {title}", "hi": "लेबल: {title}", "en": "Label: {title}"},
    "saved_listing": {"kn": "ಆನ್‌ಲೈನ್ ಪಟ್ಟಿ: {title}", "hi": "ऑनलाइन लिस्टिंग: {title}",
                      "en": "Online listing: {title}"},
    # "Source: X (checked 2026-12-27)" at the end of legal answers
    "source_line": {"kn": "ಮೂಲ:", "hi": "स्रोत:", "en": "Source:"},
    "source_checked": {"kn": "ಪರಿಶೀಲಿಸಿದ್ದು", "hi": "जाँच की तारीख़", "en": "checked"},
    "journey_chat": {"kn": "ಮಾತುಕತೆ ಮುಂದುವರಿಸಿ", "hi": "बातचीत जारी रखें",
                     "en": "Continue the chat"},
    "journey_listen": {"kn": "ಕೇಳಿ", "hi": "सुनें", "en": "Listen"},
    "journey_no_voice": {
        "kn": "ಈ ಫೋನ್‌ನಲ್ಲಿ ಕನ್ನಡ ಧ್ವನಿ ಇಲ್ಲ.", "hi": "इस फ़ोन में हिंदी आवाज़ नहीं है।",
        "en": "This phone has no voice for this language.",
    },
    # Reminders (Phase 9). {title} is a step title, {date} DD-MM-YYYY.
    "reminder_due": {
        "kn": "⏰ ನೆನಪು: \"{title}\" ಹಂತದ ಕೊನೆಯ ದಿನಾಂಕ {date}. ಇಲ್ಲಿ ಉತ್ತರಿಸಿ, ಮುಗಿಸಲು ನಾನು ಸಹಾಯ ಮಾಡುತ್ತೇನೆ.",
        "hi": "⏰ याद दिला दूँ: \"{title}\" की आख़िरी तारीख़ {date} है। यहाँ जवाब दें, मैं इसे पूरा करने में मदद करूँगी।",
        "en": "⏰ Reminder: \"{title}\" is due on {date}. Reply here and I'll help you finish it.",
    },
    "reminder_overdue": {
        "kn": "⏰ ನೆನಪು: \"{title}\" ಹಂತದ ಕೊನೆಯ ದಿನಾಂಕ {date} ಆಗಿತ್ತು. ಇನ್ನೂ ಮಾಡಬಹುದು. ಇಲ್ಲಿ ಉತ್ತರಿಸಿ, ನಾನು ಸಹಾಯ ಮಾಡುತ್ತೇನೆ.",
        "hi": "⏰ याद दिला दूँ: \"{title}\" की आख़िरी तारीख़ {date} थी। अब भी कर सकती हैं। यहाँ जवाब दें, मैं मदद करूँगी।",
        "en": "⏰ Reminder: \"{title}\" was due on {date}. You can still do it. Reply here and I'll help.",
    },
    "reminder_next": {
        "kn": "👋 ನಮಸ್ಕಾರ! ನಿಮ್ಮ ಮುಂದಿನ ಹಂತ: \"{title}\" ({done}/{total} ಮುಗಿದಿದೆ). ಮುಂದುವರಿಸಲು ಇಲ್ಲಿ ಉತ್ತರಿಸಿ.",
        "hi": "👋 नमस्ते! आपका अगला कदम: \"{title}\" ({done}/{total} पूरे)। आगे बढ़ने के लिए यहाँ जवाब दें।",
        "en": "👋 Hello! Your next step: \"{title}\" ({done}/{total} done). Reply here to continue.",
    },
    # Short text for the {{1}} of the approved template (outside the 24-hour window).
    "reminder_tpl_due": {"kn": "\"{title}\" — ಕೊನೆಯ ದಿನಾಂಕ {date}",
                         "hi": "\"{title}\" — आख़िरी तारीख़ {date}",
                         "en": "\"{title}\" is due on {date}"},
    "reminder_tpl_next": {"kn": "ನಿಮ್ಮ ಮುಂದಿನ ಹಂತ: \"{title}\"",
                          "hi": "आपका अगला कदम: \"{title}\"",
                          "en": "your next step: \"{title}\""},
    # "A rule changed" notice (plan §6.13 step 5). {source} is the official source's title.
    "notice_changed": {
        "kn": "📢 ಅಧಿಕೃತ ಮಾಹಿತಿ ಬದಲಾಗಿದೆ: {source}. ಇದು ನಿಮ್ಮ \"{title}\" ಹಂತವನ್ನು ಬದಲಾಯಿಸಬಹುದು. ಏನು ಹೊಸದು ಎಂದು ತಿಳಿಯಲು ಇಲ್ಲಿ ಉತ್ತರಿಸಿ.",
        "hi": "📢 सरकारी जानकारी बदली है: {source}। इससे आपका \"{title}\" कदम बदल सकता है। क्या नया है, जानने के लिए यहाँ जवाब दें।",
        "en": "📢 An official source was updated: {source}. This may change your step \"{title}\". Reply here and I'll explain what's new.",
    },
    "notice_label": {
        "kn": "🏷️ ನಿಮ್ಮ ಲೇಬಲ್ ಬದಲಾಯಿಸಬೇಕಾಗಬಹುದು. ಹೊಸದು ಮಾಡಲು \"ಹೊಸ ಲೇಬಲ್\" ಎಂದು ಉತ್ತರಿಸಿ.",
        "hi": "🏷️ आपके लेबल में बदलाव की ज़रूरत हो सकती है। नया बनाने के लिए \"नया लेबल\" लिखें।",
        "en": "🏷️ Your label may need a change. Reply \"new label\" to make a new one.",
    },
    "notice_tpl": {"kn": "{source} ಬದಲಾಗಿದೆ; ನಿಮ್ಮ \"{title}\" ಹಂತ ನೋಡಿ",
                   "hi": "{source} बदला है; अपना \"{title}\" कदम देखें",
                   "en": "{source} was updated; please check your step \"{title}\""},
}


def t(key: str, language: Optional[str] = None, **kwargs: str) -> str:
    """Get a fixed message in the user's language (falls back to English)."""
    entry = STRINGS[key]
    text = entry.get("all") or entry.get(language or DEFAULT_LANGUAGE) or entry[DEFAULT_LANGUAGE]
    return text.format(**kwargs) if kwargs else text
