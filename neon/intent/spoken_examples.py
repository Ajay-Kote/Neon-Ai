"""Public training examples for spoken requests and transcription variants."""

SPOKEN_EXAMPLES = {
    "conversation": (
        "Walk me through how to close a frozen editor myself",
        "What would happen if somebody dragged a shortcut into the recycle bin",
        "Leave the speakers alone and tell me how sound levels are measured",
        "I heard the phrase clear your clipboard. What is that referring to",
        "Don't click it. Can you explain what that button usually does",
        "खुद माउस से चयन करने का तरीका समझाइए",
        "अगर कोई फ़ोल्डर दूसरी ड्राइव पर भेज दे तो उसके शॉर्टकट का क्या होगा",
        "कोई बटन मत दबाना, मुझे बस उसका काम समझाओ",
        "Mouse ka scroll apne aap kaise karu samjha do",
        "Suppose wo folder delete ho jata toh kya hota",
        "Chhedna mat settings ko, sound balance ka meaning bol",
        "Select all kisko bolte hain bas bata dena",
        "Yaar bore ho raha hu koi chutkula sunao",
    ),
    "mouse": (
        "Browser me maaus ki chakri thodi upar ghuma",
        "Mows ka pointer left kone tak le jao",
        "Whel down krdo notes wali screen pe",
        "Karsar ko us icon pe le jaake do bar dabao",
        "Pad pe rol karke zara niche jao",
        "स्क्रीन पर माउस का तीर बाईं तरफ ले जाओ",
        "Give the mouse wheel a little nudge upward in this document",
    ),
    "writing": (
        "Note pad pe likh dena shukriya milte hain",
        "Text box me jo bolu word to word type kr",
        "Keyboard se cntrl end dabana",
        "Iditar me line likh do kal office band hai",
        "जहाँ लिखने का निशान दिख रहा है वहाँ नमस्ते टाइप करो",
    ),
    "windows": (
        "Program rehne de uski windo minimize kr",
        "Samne khula hua panel cross karke hata de",
        "Windo ko poori screen me phaila do",
        "जो विंडो आगे है उसे टास्कबार में भेज दो",
    ),
    "clipboard": (
        "Jo text mark kiya hai use clip bord par lelo",
        "Copy hua text idhar pest krdo",
        "Clibord me abhi kya pada hai dikha",
    ),
    "audio": (
        "Speekar ka sound thora tez karna",
        "Awaaj ka level bas halka kam kr",
        "इसकी आवाज़ थोड़ी ऊँची करो",
    ),
    "contextual": (
        "Scroll to the one immediately before that result",
        "Us list me jo iske just pehle tha woh wala dikha",
        "जो विकल्प अभी चुना उसके ठीक नीचे वाला दिखाओ",
    ),
    "ambiguous": (
        "My desktop needs sorting out somehow",
        "Jo bhi theek lage wo kar dena computer pe",
        "कुछ करना है इस पर, समझ रहे हो न",
    ),
}

SPOKEN_MULTI_EXAMPLES = (
    (("system", "audio"), (
        "Tell me the remaining charge, also bring the sound level down",
        "Kitna charge bacha hai bolke audio ko zara low kr",
        "चार्ज कितना बचा है बताकर आवाज़ धीमी कर दो",
    )),
    (("mouse", "writing"), (
        "Scroll up a bit in the editor and press the home key",
        "Edtr me skrol up karke home key daba",
        "एडिटर में ऊपर स्क्रॉल करके होम कुंजी दबाओ",
    )),
)
