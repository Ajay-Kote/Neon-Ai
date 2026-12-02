"""Exemplars used by the multilingual nearest-neighbor router."""

EXAMPLES = {
    "conversation": (
        "Hello, how are you?", "Tell me an interesting fact", "Good morning, how have you been?",
        "Explain why the sky is blue", "Can you recommend a book?", "Thanks for your help",
        "नमस्ते, आप कैसी हैं?", "कोई रोचक बात बताओ", "मेरी मदद करने के लिए धन्यवाद",
        "Hello, tum kaisi ho?", "Koi interesting kahani sunao", "Shukriya, aaj ka din kaisa tha?",
        "Could you explain how files are organized?", "What does copy and paste mean?",
    ),
    "applications": (
        "Open Chrome", "Launch the Notepad application", "Find the installed browser", "Start Calculator",
        "कैलकुलेटर ऐप खोलो", "इंस्टॉल किए गए ऐप दिखाओ", "कौन सा ब्राउज़र इंस्टॉल है?",
        "Chrome chalu kar do", "Notepad app launch karo", "Mere installed apps dikhao",
    ),
    "windows": (
        "Focus the existing Notepad window", "Minimize this window", "Show all open windows",
        "Close the selected window", "Switch to the other app window",
        "इस विंडो को छोटा करो", "खुली हुई विंडो दिखाओ", "नोटपैड की विंडो सामने लाओ",
        "Yeh window minimize kar do", "Doosri window pe switch karo", "Saari khuli windows dikhao",
        "Take a screenshot of my second monitor", "Capture my current window", "Take a screenshot",
        "Chrome ka screenshot lo", "Screenshot lekar save karo", "मौजूदा विंडो का स्क्रीनशॉट लो",
    ),
    "audio": (
        "Lower the volume a little", "Mute the computer speakers", "What is the current sound level?",
        "Make playback louder", "Unmute the sound",
        "आवाज़ थोड़ी कम करो", "स्पीकर की आवाज़ बंद करो", "वॉल्यूम कितना है?",
        "Thoda awaaz kam karo", "Sound mute kar do", "Volume kitni hai?",
    ),
    "brightness": (
        "Dim the screen", "Increase the display brightness", "How bright is the monitor?",
        "Set the second monitor brightness to sixty",
        "स्क्रीन की चमक कम करो", "डिस्प्ले की ब्राइटनेस बढ़ाओ", "मॉनिटर कितना चमकीला है?",
        "Screen ki roshni badhao", "Display brightness kam kar do", "Monitor ki brightness batao",
    ),
    "file_discovery": (
        "Find my resume file", "Search for a folder in Downloads", "Open the report from my Desktop",
        "List files in Documents", "Show recently modified PDFs", "Where did you find the file?",
        "मेरी रिज़्यूमे फ़ाइल ढूँढो", "डाउनलोड में फ़ोल्डर खोजो", "डेस्कटॉप से रिपोर्ट खोलो",
        "Resume kahan pada hai?", "Downloads ki files dikhao", "Desktop wali PDF kholo",
    ),
    "file_management": (
        "Copy the resume into Downloads", "Create a folder on the desktop", "Move my report to Documents",
        "Rename this file", "Delete that folder", "Make a new empty text file",
        "इस फ़ाइल की कॉपी डाउनलोड में रखो", "डेस्कटॉप पर नया फ़ोल्डर बनाओ", "रिपोर्ट का नाम बदलो",
        "File Downloads mein copy karo", "Desktop pe naya folder banao", "Is folder ka naam badlo",
    ),
    "mouse": (
        "Move the mouse cursor to the center", "Scroll down a little", "Double click at these coordinates",
        "Drag from this point to that point", "What are the monitor dimensions?",
        "माउस को यहाँ ले आओ", "थोड़ा नीचे स्क्रॉल करो", "इस जगह राइट क्लिक करो",
        "Neeche thoda scroll kar do", "Cursor kidhar hai?", "Mouse se right click karo",
    ),
    "writing": (
        "Write a Java program in Notepad", "Type Hello World", "Press Enter twice",
        "Compose a leave application in the editor", "Select all the text", "In Notepad, write some lines about AI",
        "नोटपैड में जावा कोड लिखो", "एंटर दबाओ", "यह वाक्य टाइप करो",
        "Notepad mein Java code likho", "Mera naam type karo", "Enter dabao",
    ),
    "clipboard": (
        "Read the clipboard", "Clear my clipboard", "Paste what I copied into Notepad",
        "Copy the selected text", "Set the clipboard text", "Select everything and copy it",
        "क्लिपबोर्ड में क्या है?", "कॉपी किया हुआ टेक्स्ट पेस्ट करो", "क्लिपबोर्ड खाली करो",
        "Clipboard mein kya hai?", "Copy kiya hua paste karo", "Sab select karke copy kar do",
    ),
    "system": (
        "Check my battery percentage", "How much RAM is in use?", "Report CPU load",
        "Tell me the current time", "What can you control on this Windows PC?",
        "बैटरी कितनी बची है?", "रैम का उपयोग बताओ", "अभी कितने बजे हैं?",
        "Battery kitni bachi hai?", "CPU usage check karo", "Abhi time batao",
        "How much free space is on my C drive?", "Which running process uses the most memory?",
        "How long has the computer been running?", "Show local network link status and traffic",
        "Is there a CPU or GPU temperature reading?", "मेरे लैपटॉप का तापमान कितना है?",
        "कौन सा प्रोग्राम सबसे ज़्यादा मेमोरी ले रहा है?", "C drive mein kitni storage free hai?",
        "Laptop kab se chal raha hai?", "Network adapter ka connection status batao",
    ),
    "contextual": (
        "Open the first one", "Do that to the second one", "What about the other one?", "The one from earlier",
        "पहला वाला खोलो", "उसी को फिर से करो", "दूसरे वाले का क्या?",
        "Pehla wala kholo", "Dusre wale ka kya?", "Usi ko phir se karo",
    ),
    "complex": (
        "Find my resume and copy it to Downloads", "Open Notepad and type hello",
        "Dim the display and mute the speakers", "Check the battery, then open the calculator",
        "रिपोर्ट ढूँढो और उसकी कॉपी बनाओ", "नोटपैड खोलो और उसमें पत्र लिखो", "आवाज़ और चमक दोनों कम करो",
        "Resume dhoondho aur Downloads mein copy karo", "Notepad kholo aur letter likho", "Awaaz aur brightness dono kam karo",
    ),
}

# These are intentionally varied including transliteration, fragmentary STT,
# indirect requests, and hard negatives that ask about a capability.
ADDITIONAL_EXAMPLES = {
    "conversation": (
        "Nice to meet you, how's your day going?", "Quick question: what is a file shortcut?",
        "What does a window do in a desktop environment?", "How is computer sound measured?",
        "Explain the difference between moving and duplicating documents.",
        "How can I paste text myself?", "What if I accidentally removed a directory?",
        "Please leave my files alone and explain the term application.",
        "Write a fable about a rabbit.", "Does your assistant work without internet?",
        "आज का दिन कैसा जा रहा है?", "कंप्यूटर की विंडो और टैब में क्या अंतर होता है?",
        "मैं अपने आप पाठ कैसे चिपका सकता हूँ?", "फ़ोल्डर हटाने से क्या होता है?",
        "कुछ बदलना नहीं, केवल समझाओ कि ऐप क्या होता है।", "समुद्र पर कविता सुनाओ।",
        "Aaj kaise chal rha hai, sab badhiya?", "Desktop khidki ka matlab kya hota hai?",
        "Copy paste ka feature kis kaam ka hota hai?", "Files ko haath mat lagana, bas shortcut ka meaning bata.",
        "Agar documents delete kar diye toh kya hoga?", "Ek sher par kahani sunao.",
        "Mera laptop use kiye bina bata ki CPU kya hota hai.", "File move aur copy ka difference explain kar.",
    ),
    "applications": (
        "Get the browser running", "Bring up the Excel program", "What software is available on this machine?",
        "मेरे लैपटॉप पर मौजूद प्रोग्राम बताइए", "क्रोम वाला प्रोग्राम चलाइए", "स्प्रेडशीट ऐप शुरू करें",
        "Brwser chala de", "Chrome start krna pls", "Kaun kaun se software is laptop pe hai?",
        "Calculator app chalu krde", "Excel program run karva do",
    ),
    "windows": (
        "Put the current app out of the way but keep it open", "Make that window take up the whole screen",
        "Send this program window to the foreground", "Dismiss the current application window",
        "यह खिड़की सामने ले आएँ", "इस विंडो को टास्कबार पर भेजिए", "यह खुली हुई विंडो बंद करें",
        "Khidki full screen karo", "Jo winow samne hai use band kr dena", "App ko pichhe bhej do, close mat karna",
        "Saamne wali window side kar do", "Window phir full size karo",
    ),
    "audio": (
        "The playback is too loud; bring it down", "Turn sound back on", "Go one step louder on the speakers",
        "लैपटॉप की ध्वनि ज़रा धीमी करें", "म्यूट हटाकर आवाज़ वापस लाएँ", "ध्वनि का स्तर बढ़ाइए",
        "Avaz dhimi karna", "Sound halka kr de", "Spkr ka vol thoda ghata do", "Awaaj waps on kar",
        "Laptop ki awaz bohot tez hai, dhimi karo", "Volume upar le ja",
    ),
    "brightness": (
        "The screen is hurting my eyes, make it darker", "Give the external display a little more light",
        "Reduce how bright this monitor looks", "मॉनिटर की रोशनी थोड़ी घटाएँ", "स्क्रीन का प्रकाश बढ़ाइए",
        "Dsply ki light thodi low karo", "Screen ki roshni bilkul kam krdo", "Monitr jyada ujla kar do",
        "Display ki chamak ghata dena", "Screen chubh rhi hai, roshni zara kam kar",
    ),
    "file_discovery": (
        "Where is that PDF receipt stored?", "Look for a directory inside my project folder",
        "Read the names of the folders on my desktop", "Get the last edited document from Downloads",
        "यह रसीद कौन से फ़ोल्डर में है?", "प्रोजेक्ट के अंदर वाली डायरेक्टरी तलाशिए", "दस्तावेज़ में सबसे नई फ़ाइल दिखाइए",
        "Kis folder ke andar ye PDF hai?", "Document ka location pata laga", "Project ke andar wali directory talash karo",
        "Downloads se sabse recent file dekhni hai", "Woh spreadsheet kahan rakhi hai?",
    ),
    "file_management": (
        "Put a spare copy of the invoice into my other folder", "Give the current document a different filename",
        "Send the unused document to the recycle bin", "Make a fresh directory called Archive",
        "इस दस्तावेज़ की दूसरी प्रति वहाँ रखिए", "चुने हुए दस्तावेज़ को नया नाम दें", "बेकार फ़ाइल रीसायकल बिन में भेजें",
        "Is daftari file ka naam naya rakh do", "Purana document trash me daalo", "Duplicate copy dusri directory mein rakh",
        "Ek khaali file bana dena", "Wali file ko seedha Documents me shift karo",
    ),
    "mouse": (
        "Wheel the page downward", "Click twice where the cursor is now", "How far left is the mouse pointer?",
        "माउस व्हील नीचे घुमाएँ", "जहाँ पॉइंटर दिख रहा है वहीं क्लिक करें", "कर्सर को कोने तक खींचें",
        "Mouse wheel se niche jana", "Krser ko left kone le aa", "Pointer jahan ruka hai dabal click kro",
        "Neeche sroll kar zara", "Mouse arrow ka location bta",
    ),
    "writing": (
        "Put these literal characters in the editor", "Draft a quick request for time off in the text app",
        "Tap the Return key after you type my name", "Within the editor add a sentence about clouds",
        "एडिटर में मेरा नाम भरकर रिटर्न दबाएँ", "टेक्स्ट वाले ऐप में छोटा संदेश लिखें", "इसे शब्दशः टाइप करें",
        "Text editor me exact ye likh", "Edtr khula hai, mera naam daal do", "Type kar ke return dabana",
        "Notpad me chhutti ke liye patra taiyar karo", "Typing wali jagah nayi line daal",
    ),
    "clipboard": (
        "What text is currently on the clipboard?", "Put the contents I copied into the text field",
        "Remove all copied data from the clipboard", "Copy the editor selection for later",
        "अभी क्लिपबोर्ड में रखा टेक्स्ट दिखाएँ", "कॉपी किया हुआ पाठ लगा दें", "क्लिपबोर्ड की सामग्री मिटाएँ",
        "Clpboard me abhi kya rakha hai", "Copy hua matter yahan chipka", "Clip board pura saaf kar de",
        "Paste kar do jo abhi copy hua tha", "Selection ko copy karna",
    ),
    "system": (
        "Is my machine low on battery right now?", "How much working memory is left?",
        "Show the current clock and processor statistics", "What hardware details can you read locally?",
        "लैपटॉप का बचा हुआ चार्ज बताइए", "कितनी मेमोरी खाली है?", "प्रोसेसर के इस्तेमाल की जानकारी दें",
        "Kitni charging reh gai laptop me", "Machine ka CPU speed usage bata", "RAM khali kitni bachi?",
        "Samay kitna hua abhi", "Kitna processor load aa raha h",
    ),
    "contextual": (
        "Use the third entry in those results", "A tiny bit lower this time", "Put my name there as well",
        "इन नतीजों की चौथी वाली चुनिए", "इस बार थोड़ा कम", "वहीं इसमें मेरा उपनाम भी जोड़ें",
        "Us result list me teesra wala", "Bas pichli setting se thoda kam", "Wahi editor me mera surname bhi daalo",
        "Pichle result mein neeche se pehla", "Isi ko zara aur thoda badhao",
    ),
    "ambiguous": (
        "Please take care of it", "Do the thing I asked before", "Could you make that right?", "Go ahead now",
        "वो काम कर दीजिए", "इसे ठीक से कर दो", "वही काम फिर से करना", "आगे बढ़ सकते हैं?",
        "Wala kaam kar na", "Jo bola tha waisa kro", "Usi cheez ko kar do", "Aage chalo theek hai",
    ),
}

# Labels here are actual capability targets. The complex marker is also
# learned to help the router look for independent clause support.
MULTI_EXAMPLES = (
    (("file_discovery", "file_management"), (
        "Find the receipt then save a duplicate to my desktop",
        "रसीद ढूँढो और उसकी दूसरी प्रति डेस्कटॉप पर रखो",
        "Bill dhund ke desktop me uski ek aur copy rakh do",
    )),
    (("applications", "writing"), (
        "Get the text editor running and add a quick note",
        "टेक्स्ट एडिटर खोलकर उसमें एक छोटा नोट लिखें",
        "Text wala editor chalu karke thoda sa note likh de",
    )),
    (("audio", "brightness"), (
        "Lower the speaker output and turn up monitor brightness",
        "स्पीकर की आवाज़ घटाएँ और मॉनिटर की रोशनी बढ़ाएँ",
        "Awaaj neeche aur monitor ki light upar krde",
    )),
    (("system", "applications"), (
        "Show my RAM usage and start the browser",
        "रैम का इस्तेमाल बताकर ब्राउज़र शुरू करें",
        "RAM ka use bta phir browser chala",
    )),
    (("windows", "brightness"), (
        "Move the current window out of view and dim the screen",
        "वर्तमान विंडो छोटी करके स्क्रीन मंद करें",
        "Window ko chhota aur screen ki roshni low karo",
    )),
    (("audio", "applications"), (
        "Launch the calculator and mute playback", "कैलकुलेटर खोलकर आवाज़ बंद करें",
        "Calculator chala aur sound mute krna",
    )),
    (("system", "clipboard"), (
        "Check the processor load and read copied text", "सीपीयू का लोड बताकर कॉपी किया पाठ दिखाएँ",
        "CPU ka load bata aur copied text bhi dikha",
    )),
    (("clipboard", "writing"), (
        "Type my name and copy the selection", "मेरा नाम टाइप करो और चयन कॉपी करो",
        "Mera naam type krke selection copy karna",
    )),
)

EXAMPLES = {label: (*EXAMPLES.get(label, ()), *extra) for label, extra in ADDITIONAL_EXAMPLES.items()} | {
    "complex": EXAMPLES["complex"],
}

CAPABILITY_DESCRIPTIONS = {
    "conversation": ("Explanations, questions, greetings and creative chat without operating the computer.",
                     "जानकारी, बातचीत, उदाहरण या संभावित नतीजे समझाना।",
                     "Sirf samjhana ya baat karna, computer par koi kaam nahi."),
    "applications": ("Installed programs, start or find a named app.", "इंस्टॉल किए गए प्रोग्राम खोजना और चलाना।",
                     "Installed application ko dhoondhna ya chalana."),
    "windows": ("Working with an already open window: focus, resize, minimize, maximize or close.",
                "खुली हुई विंडो का आकार बदलना, सामने लाना या बंद करना।", "Khuli hui window ko manage karna."),
    "audio": ("Playback volume, speaker loudness, muting and restoring sound.", "स्पीकर की ध्वनि और वॉल्यूम बदलना।",
              "Speaker ki awaaz aur volume control."),
    "brightness": ("Light level of a screen, monitor or display.", "मॉनिटर या स्क्रीन की रोशनी बदलना।",
                   "Screen aur monitor ki chamak control."),
    "file_discovery": ("Search and report locations of folders or documents, list or open a local result.",
                       "दस्तावेज़ और फ़ोल्डर ढूँढना, दिखाना या खोलना।", "Local file ka pata lagana ya usse kholna."),
    "file_management": ("Mutate local files or folders by moving, copying, renaming, creating or recycling.",
                        "स्थानीय फ़ाइलें बनाना, हटाना, नाम बदलना या उनकी प्रति बनाना।",
                        "File ya folder ki copy, rename, move, delete aur banana."),
    "mouse": ("Pointer location, move, click, scroll or drag the mouse.", "माउस, पॉइंटर, क्लिक और स्क्रॉल।",
              "Mouse cursor, click, drag aur scrolling ka control."),
    "writing": ("Type or compose text in an editor, press keys and select text.", "एडिटर में लिखना, टाइप करना या कुंजी दबाना।",
                "Editor me likhna, typing aur keyboard key dabana."),
    "clipboard": ("Copied text, clipboard contents, copy and paste selection.", "क्लिपबोर्ड में रखा या कॉपी किया हुआ पाठ।",
                  "Clipboard aur copy paste ka kaam."),
    "system": ("Read battery, time, CPU, RAM and current machine information.", "बैटरी, समय, सीपीयू और रैम की जानकारी।",
               "Machine ki battery, time, CPU aur RAM status."),
    "contextual": ("Refer to a selected or numbered result, or adjust the previous target a bit more.",
                   "पिछले चुने हुए नतीजे या सेटिंग का संदर्भ।", "Pichhle result ya setting ke liye is baar ka badlav."),
    "ambiguous": ("An unspecified instruction with no clear action or target.", "बिना स्पष्ट लक्ष्य या काम का निर्देश।",
                  "Koi unclear kaam jisme target ya action samajh nahi aa raha."),
}

# Contrastive pairs keep questions about operating the desktop separate from
# direct requests, particularly when both contain the same technical nouns.
EXAMPLES["conversation"] += (
    "Why is the clipboard useful in desktop software?", "What is a clipboard and when would someone use it?",
    "Can you describe what people use the built-in clipboard for?",
    "What is a window used for when I run a program?", "What does a file search actually do?",
    "क्लिपबोर्ड का उपयोग समझाइए।", "कंप्यूटर के क्लिपबोर्ड का मतलब क्या होता है?",
    "किसी फ़ोल्डर को खुद खोजने का तरीका बताइए।",
    "Clpboard kis cheez ke liye hota hai?", "Clipboard se hota kya hai, concept bata.",
    "Clip board ka matlab examples ke saath bata.", "Copy paste se computer me kya hota hai?",
    "Awaz ki settings kaise kaam karti hain?", "Window chhoti karne ka matlab kya hai?",
)
EXAMPLES["brightness"] += (
    "Make the laptop panel darker", "Dim this bright laptop display", "Cut back the panel backlight",
    "लैपटॉप की स्क्रीन का प्रकाश कम करें", "Laptop panel ki backlight kam kar do",
)
EXAMPLES["file_management"] += (
    "Transfer the image to my photos directory", "Put the picture in my Pictures collection",
    "चित्र को फ़ोटो वाले स्थान पर भेजें", "Image ko photos wale folder me daal",
)
