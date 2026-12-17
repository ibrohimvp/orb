"""Orb translations: English (source), Russian, Uzbek.

Code uses English text: tr("Phone ready"). This file holds the Russian and Uzbek versions.
If no translation is found, the English text is shown.
"""

LANGS = [("en", "English"), ("ru", "Русский"), ("uz", "O'zbekcha")]
_lang = "en"


def set_lang(code):
    global _lang
    _lang = code if code in ("en", "ru", "uz") else "en"


def lang():
    return _lang


def tr(text, **kw):
    if _lang != "en":
        row = T.get(text)
        if row:
            text = row[0] if _lang == "ru" else row[1]
    return text.format(**kw) if kw else text


def tr_phone(msg):
    """Translates an English message from the phone, either as a whole or as "head: detail"."""
    if _lang == "en" or not msg:
        return msg
    if msg in T:
        return tr(msg)
    head, sep, rest = msg.partition(": ")
    if sep and head in T:
        return tr(head) + ": " + rest
    return msg


# english: (russian, uzbek)
T = {
    # adb and connection
    "adb not found": ("adb не найден", "adb topilmadi"),
    "Allow USB debugging on the phone": ("Разрешите отладку по USB на телефоне", "Telefonda USB debugging ruxsatini tasdiqlang"),
    "Phone not found. Android: check the USB cable and USB debugging. iPhone: install Apple Devices (or iTunes) and tap Trust on the phone": (
        "Телефон не найден. Android: проверьте USB-кабель и отладку по USB. iPhone: установите Apple Devices (или iTunes) и нажмите «Доверять» на телефоне",
        "Telefon topilmadi. Android: USB kabel va USB debugging'ni tekshiring. iPhone: Apple Devices (yoki iTunes) o'rnating va telefonda «Ishonish»ni bosing"),
    "Orb app is not installed on the phone: install it from the Files section": (
        "Приложение Orb не установлено на телефоне: установите его в разделе «Файлы»",
        "Telefonda Orb ilovasi o'rnatilmagan: Fayllar bo'limidan o'rnating"),
    "Phone ready": ("Телефон готов", "Telefon tayyor"),
    "iPhone found: open the Orb app on it and keep it on the screen": (
        "iPhone найден: откройте на нём приложение Orb и держите его на экране",
        "iPhone topildi: undagi Orb ilovasini oching va ekranda ochiq qoldiring"),
    "Connected: {model} (iOS {ios})": ("Подключено: {model} (iOS {ios})", "Ulandi: {model} (iOS {ios})"),
    "Phone is hot": ("Телефон нагрелся", "Telefon qizib ketdi"),
    "Tele": ("Теле", "Tele"),
    "Connected": ("Подключено", "Ulandi"),
    "Connection lost, reconnecting...": ("Связь потеряна, переподключение...", "Aloqa uzildi, qayta ulanmoqda..."),
    "Waiting for phone...": ("Ожидание телефона...", "Telefon kutilmoqda..."),
    "Waiting for phone": ("Ожидание телефона", "Telefon kutilmoqda"),
    "Connected: {model} (Android {android})": ("Подключено: {model} (Android {android})", "Ulandi: {model} (Android {android})"),
    "Phone not connected": ("Телефон не подключён", "Telefon ulanmagan"),
    # cameras
    "Front": ("Фронтальная", "Old"),
    "Main": ("Основная", "Asosiy"),
    "Ultra wide": ("Широкоугольная", "Keng burchak"),
    "Macro": ("Макро", "Makro"),
    "Logical": ("Логическая", "Mantiqiy"),
    "Depth/auxiliary": ("Глубина/вспомогательная", "Chuqurlik/yordamchi"),
    "Wide": ("Шир.", "Keng"),
    # white balance and focus
    "Auto": ("Авто", "Avto"),
    "Daylight (~5500K)": ("Дневной свет (~5500K)", "Kunduzgi (~5500K)"),
    "Cloudy (~6500K)": ("Облачно (~6500K)", "Bulutli (~6500K)"),
    "Shade (~7500K)": ("Тень (~7500K)", "Soya (~7500K)"),
    "Twilight": ("Сумерки", "Shom"),
    "Fluorescent (~4000K)": ("Люминесцентная (~4000K)", "Lyuminestsent (~4000K)"),
    "Warm fluorescent (~3000K)": ("Тёплая люминесцентная (~3000K)", "Iliq lyuminestsent (~3000K)"),
    "Incandescent (~2700K)": ("Лампа накаливания (~2700K)", "Cho'g'lanma (~2700K)"),
    "Kelvin (manual)": ("Кельвин (вручную)", "Kelvin (qo'lda)"),
    "searching": ("поиск", "izlanmoqda"),
    "in focus": ("в фокусе", "fokusda"),
    "not found": ("не найден", "topilmadi"),
    # recording and virtual camera
    "Video size changed, recording stopped": ("Размер видео изменился, запись остановлена",
                                              "Video o'lchami o'zgardi, yozuv to'xtadi"),
    "Recording error: {e}": ("Ошибка записи: {e}", "Yozuv xatosi: {e}"),
    "No video yet": ("Видео ещё не поступило", "Video hali kelmadi"),
    "Could not record: {e}": ("Не удалось записать: {e}", "Yozib bo'lmadi: {e}"),
    "Saved: {name}": ("Сохранено: {name}", "Saqlandi: {name}"),
    "Saved: {name} ({mb:.1f} MB)": ("Сохранено: {name} ({mb:.1f} МБ)", "Saqlandi: {name} ({mb:.1f} MB)"),
    "Recording: {name}": ("Запись: {name}", "Yozilmoqda: {name}"),
    "Virtual camera on: {dev} ({w}x{h})": ("Виртуальная камера включена: {dev} ({w}x{h})",
                                           "Virtual kamera yoqildi: {dev} ({w}x{h})"),
    "Virtual camera off": ("Виртуальная камера выключена", "Virtual kamera o'chirildi"),
    "Virtual camera not found. Install OBS Studio (it adds its own virtual camera driver), then turn it on again.": (
        "Виртуальная камера не найдена. Установите OBS Studio (он добавляет свой драйвер виртуальной камеры) и включите снова.",
        "Virtual kamera topilmadi. OBS Studio'ni o'rnating (u o'zining virtual kamera drayverini qo'shadi), keyin qayta yoqing."),
    # menu
    "Camera": ("Камера", "Kamera"),
    "Color": ("Цвет", "Rang"),
    "Audio": ("Аудио", "Audio"),
    "View": ("Вид", "Ko'rinish"),
    "Presets": ("Пресеты", "Presetlar"),
    "Files": ("Файлы", "Fayllar"),
    "Close (Esc)": ("Закрыть (Esc)", "Yopish (Esc)"),
    # camera page
    "Lens": ("Объектив", "Linza"),
    "Resolution": ("Разрешение", "O'lcham"),
    "Bitrate": ("Битрейт", "Bitreyt"),
    "Exposure": ("Экспозиция", "Ekspozitsiya"),
    "Lock auto exposure": ("Блокировать автоэкспозицию", "Avto ekspozitsiyani qulflash"),
    "Anti-flicker": ("Антимерцание", "Miltillashga qarshi"),
    "50 Hz (Europe, Asia)": ("50 Гц (Европа, Азия)", "50 Hz (O'zbekiston)"),
    "60 Hz": ("60 Гц", "60 Hz"),
    "Off": ("Выкл.", "O'chiq"),
    "Focus": ("Фокус", "Fokus"),
    "Mode": ("Режим", "Rejim"),
    "Continuous auto": ("Непрерывный авто", "Uzluksiz avto"),
    "Tap to focus": ("Фокус касанием", "Bosib fokuslash"),
    "Manual": ("Вручную", "Qo'lda"),
    "Click the picture: focus and metering on that point.": (
        "Нажмите на изображение: фокус и замер в этой точке.",
        "Tasvirga sichqoncha bilan bosing: shu nuqtaga fokus va o'lchov."),
    "Other": ("Прочее", "Boshqa"),
    "Torch  [T]": ("Фонарик  [T]", "Chiroq  [T]"),
    "Stabilization": ("Стабилизация", "Stabilizatsiya"),
    "Noise reduction": ("Шумоподавление", "Shovqin kamaytirish"),
    "Sharpening": ("Резкость", "O'tkirlik"),
    "Fast": ("Быстро", "Tez"),
    "High quality": ("Высокое качество", "Yuqori sifat"),
    "Minimal": ("Минимально", "Minimal"),
    "Shutter longer than 1/{fps}: video drops to {f} fps.": (
        "Выдержка длиннее 1/{fps}: видео упадёт до {f} к/с.",
        "Shutter 1/{fps} dan uzun: video {f} fps ga tushadi."),
    # color page
    "White balance": ("Баланс белого", "Oq balans"),
    "Lock auto white balance": ("Блокировать автобаланс белого", "Avto oq balansni qulflash"),
    "Lower Kelvin makes the picture bluer, higher makes it warmer. You can also click the White balance card below.": (
        "Меньше Кельвин: картинка синее, больше: теплее. Можно также нажать карточку «Баланс белого» внизу.",
        "Kelvin kichik bo'lsa tasvir ko'kroq, katta bo'lsa sariqroq bo'ladi. Pastdagi \"Oq balans\" kartasini bosib ham o'zgartirish mumkin."),
    # view page
    "Grid  [G]": ("Сетка  [G]", "To'r  [G]"),
    "Focus peaking  [P]": ("Focus peaking  [P]", "Fokus peaking  [P]"),
    "Peaking sensitivity": ("Чувствительность peaking", "Peaking sezgirligi"),
    "Zebra (overexposed areas)  [Z]": ("Зебра (пересветы)  [Z]", "Zebra (o'ta yorug' joylar)  [Z]"),
    "Histogram": ("Гистограмма", "Gistogramma"),
    "Mirror": ("Зеркально", "Ko'zgu"),
    "Rotate 90°  [R]": ("Повернуть на 90°  [R]", "Aylantirish 90°  [R]"),
    "Virtual camera": ("Виртуальная камера", "Virtual kamera"),
    "For Zoom, Meet, Telegram": ("Для Zoom, Meet, Telegram", "Zoom, Meet, Telegram uchun"),
    "Mirror the output": ("Зеркалить выход", "Chiqishni ko'zgulash"),
    "Works through the OBS Studio virtual camera if OBS is installed.": (
        "Работает через виртуальную камеру OBS Studio, если OBS установлен.",
        "OBS Studio o'rnatilgan bo'lsa, uning virtual kamerasi orqali ishlaydi."),
    # presets
    "Apply": ("Применить", "Qo'llash"),
    "Save": ("Сохранить", "Saqlash"),
    "Delete": ("Удалить", "O'chirish"),
    "\"Save\" stores the current settings (lens, exposure, focus, white balance, zoom) under a name.": (
        "«Сохранить» запоминает текущие настройки (объектив, экспозиция, фокус, баланс белого, зум) под именем.",
        "\"Saqlash\" joriy sozlamalarni (linza, ekspozitsiya, fokus, oq balans, zoom) nom bilan saqlaydi."),
    "Save preset": ("Сохранить пресет", "Preset saqlash"),
    "Name:": ("Название:", "Nomi:"),
    "Delete preset '{name}'?": ("Удалить пресет «{name}»?", "'{name}' presetini o'chirasizmi?"),
    "Lecture recording": ("Запись лекции", "Dars yozish"),
    "Product photo": ("Предметная съёмка", "Mahsulot surati"),
    # files page
    "Save folder": ("Папка сохранения", "Saqlash papkasi"),
    "Choose folder": ("Выбрать папку", "Papkani tanlash"),
    "Open": ("Открыть", "Ochish"),
    "Save current frame as PNG": ("Сохранить текущий кадр в PNG", "Joriy kadrni PNG qilib saqlash"),
    "Recent files": ("Последние файлы", "Oxirgi fayllar"),
    "Phone": ("Телефон", "Telefon"),
    "Install the Orb app on the phone": ("Установить приложение Orb на телефон", "Telefonga Orb ilovasini o'rnatish"),
    "Language": ("Язык", "Til"),
    "Restart Orb now to switch the language?": ("Перезапустить Orb сейчас, чтобы сменить язык?",
                                                 "Tilni almashtirish uchun Orb hozir qayta ishga tushirilsinmi?"),
    "Orb.apk was not found in the program folder.": ("Orb.apk не найден в папке программы.",
                                                     "Orb.apk dastur papkasida topilmadi."),
    "The app was installed and opened on the phone.": ("Приложение установлено и открыто на телефоне.",
                                                       "Ilova o'rnatildi va telefonda ochildi."),
    "The phone (MIUI) did not allow installing over USB.": ("Телефон (MIUI) не разрешил установку по USB.",
                                                            "Telefon (MIUI) USB orqali o'rnatishga ruxsat bermadi."),
    "Phone not found.": ("Телефон не найден.", "Telefon topilmadi."),
    "Could not install: {out}": ("Не удалось установить: {out}", "O'rnatib bo'lmadi: {out}"),
    "The APK was copied to the phone's Download folder. On the phone open Files → Download → Orb.apk, install it, then open Orb once.\n\nTo automate this on Xiaomi: Developer options → turn on 'Install via USB'.": (
        "APK скопирован в папку Download на телефоне. На телефоне откройте Файлы → Download → Orb.apk, установите и один раз откройте Orb.\n\nЧтобы на Xiaomi это работало автоматически: Для разработчиков → включите «Установка через USB».",
        "APK telefonning Download papkasiga ko'chirildi. Telefonda Fayllar → Download → Orb.apk ni ochib o'rnating, keyin Orb'ni bir marta oching.\n\nXiaomi'da buni avtomatlashtirish uchun: Dasturchilar uchun → 'USB orqali o'rnatish' ni yoqing."),
    # bottom bar
    "EXPOSURE": ("ЭКСПОЗИЦИЯ", "EKSPOZITSIYA"),
    "OPTICS": ("ОПТИКА", "OPTIKA"),
    "COLOR": ("ЦВЕТ", "RANG"),
    "SHUTTER": ("ВЫДЕРЖКА", "SHUTTER"),
    "FOCUS": ("ФОКУС", "FOKUS"),
    "WHITE BAL.": ("БАЛАНС Б.", "OQ BALANS"),
    "MANUAL": ("РУЧН.", "QO'LDA"),
    "AUTO": ("АВТО", "AVTO"),
    "Also save a DNG (RAW) file with the photo": ("Сохранять вместе с фото файл DNG (RAW)",
                                                  "Surat bilan birga DNG (RAW) fayl ham saqlansin"),
    "Full-resolution photo from the main camera (takes a few seconds)": (
        "Фото в полном разрешении с основной камеры (занимает несколько секунд)",
        "Asosiy kameraning to'liq o'lchamdagi surati (bir necha soniya oladi)"),
    "Take photo  [Space]": ("Сделать фото  [Space]", "Surat olish  [Space]"),
    "Record video  [Ctrl+R]": ("Запись видео  [Ctrl+R]", "Video yozish  [Ctrl+R]"),
    # scale popup
    "Shutter (exposure time)": ("Выдержка", "Shutter (ekspozitsiya vaqti)"),
    "EV (exposure compensation)": ("EV (экспокоррекция)", "EV (ekspozitsiya tuzatish)"),
    "only in auto mode": ("только в авторежиме", "faqat avto rejimda"),
    "Focus distance": ("Дистанция фокуса", "Fokus masofasi"),
    "(approximate)": ("(приблизительно)", "(taxminiy)"),
    "fixed": ("фикс.", "qat'iy"),
    "Continuous": ("Непрерывный", "Uzluksiz"),
    "Tap": ("Касание", "Bosib"),
    "Zoom": ("Зум", "Zoom"),
    "ZOOM": ("ЗУМ", "ZOOM"),
    "White balance (Kelvin)": ("Баланс белого (Кельвин)", "Oq balans (Kelvin)"),
    "Kelvin": ("Кельвин", "Kelvin"),
    "Wheel, drag or ← → to change": ("Колесо, перетаскивание или ← → для изменения",
                                     "G'ildirak, sudrash yoki ← → bilan o'zgartiring"),
    # audio
    "Microphone": ("Микрофон", "Mikrofon"),
    "Phone microphone to PC": ("Микрофон телефона на ПК", "Telefon mikrofoni kompyuterga"),
    "Source": ("Источник", "Manba"),
    "Gain": ("Усиление", "Kuchaytirish"),
    "Mute": ("Без звука", "Ovozsiz"),
    "Listen on this PC": ("Слушать на этом ПК", "Kompyuterda eshitish"),
    "Record sound into MP4": ("Записывать звук в MP4", "MP4 ga ovoz yozish"),
    "Noise suppression": ("Шумоподавление", "Shovqinni bostirish"),
    "Automatic gain": ("Автоусиление", "Avto daraja"),
    "Virtual microphone": ("Виртуальный микрофон", "Virtual mikrofon"),
    "Send to virtual microphone": ("Отправлять в виртуальный микрофон", "Virtual mikrofonga yuborish"),
    "Built-in microphone": ("Встроенный микрофон", "Ichki mikrofon"),
    "Wired headset (3.5 mm)": ("Проводная гарнитура (3,5 мм)", "Simli mikrofon (3.5 mm)"),
    "USB microphone": ("USB-микрофон", "USB mikrofon"),
    "Bluetooth headset": ("Bluetooth-гарнитура", "Bluetooth garnitura"),
    "Default": ("По умолчанию", "Standart"),
    "Audio is not available in this version yet.": ("Звук в этой версии пока недоступен.",
                                                    "Ovoz bu versiyada hali yo'q."),
    # phone messages (CamService)
    "Command error": ("Ошибка команды", "Buyruq xatosi"),
    "Camera {id} could not be opened": ("Не удалось открыть камеру {id}", "Kamera {id} ochilmadi"),
    "Encoder rejected this size, switched to 1920x1080": ("Кодировщик не принял этот размер, переключено на 1920x1080",
                                                           "Kodlovchi bu o'lchamni qabul qilmadi, 1920x1080 ga o'tildi"),
    "Encoder error": ("Ошибка кодировщика", "Kodlovchi xatosi"),
    "Camera disconnected (another app may be using it)": ("Камера отключена (возможно, её занимает другое приложение)",
                                                          "Kamera uzildi (boshqa ilova band qilgan bo'lishi mumkin)"),
    "Camera error": ("Ошибка камеры", "Kamera xatosi"),
    "No camera permission. Open Orb on the phone and allow it.": (
        "Нет разрешения на камеру. Откройте Orb на телефоне и разрешите.",
        "Kamera ruxsati yo'q. Telefonda Orb'ni ochib ruxsat bering."),
    "Camera could not be opened": ("Не удалось открыть камеру", "Kamera ochilmadi"),
    "Camera session failed (lower the size/fps)": ("Не удалось настроить сессию камеры (уменьшите размер/fps)",
                                                   "Kamera sessiyasi sozlanmadi (o'lcham/fps ni kamaytiring)"),
    "Session error": ("Ошибка сессии", "Sessiya xatosi"),
    "Request error": ("Ошибка запроса", "So'rov xatosi"),
    "Focus error": ("Ошибка фокуса", "Fokus xatosi"),
    "Camera is not open": ("Камера не открыта", "Kamera ochiq emas"),
    "This lens has no high-resolution mode (main camera only)": (
        "У этого объектива нет режима высокого разрешения (только основная камера)",
        "Bu linzada 64MP rejim yo'q (faqat asosiy kamerada)"),
    "Previous photo is not finished yet": ("Предыдущее фото ещё не готово", "Oldingi surat hali tugamadi"),
    "Taking high-resolution photo (a few seconds)": ("Съёмка фото в высоком разрешении (несколько секунд)",
                                                     "Katta o'lchamli surat olinmoqda (bir necha soniya)"),
    "High-resolution preview error": ("Ошибка предпросмотра высокого разрешения", "64MP oldindan ko'rish xatosi"),
    "High-resolution photo failed": ("Не удалось сделать фото высокого разрешения", "64MP surat olinmadi"),
    "High-resolution photo error": ("Ошибка фото высокого разрешения", "64MP surat xatosi"),
    "High-resolution photo timed out": ("Время фото высокого разрешения истекло", "64MP surat vaqti tugadi"),
    "High-resolution session failed": ("Не удалось настроить сессию высокого разрешения", "64MP sessiya sozlanmadi"),
    "High-resolution error": ("Ошибка высокого разрешения", "64MP xatosi"),
    "Full photo is not possible at this size. Try a smaller video size.": (
        "Полное фото невозможно при этом размере. Уменьшите размер видео.",
        "Bu o'lchamda to'liq surat olish imkoni yo'q. Video o'lchamini kamaytirib ko'ring."),
    "RAW is not available with these settings, JPEG only": ("RAW недоступен с этими настройками, только JPEG",
                                                            "RAW bu sozlamada mavjud emas, faqat JPEG olinadi"),
    "Photo failed": ("Фото не получилось", "Surat olinmadi"),
    "Taking photo...": ("Съёмка...", "Surat olinmoqda..."),
    "Photo error": ("Ошибка фото", "Surat xatosi"),
    "DNG error": ("Ошибка DNG", "DNG xatosi"),
    "Microphone could not be opened": ("Не удалось открыть микрофон", "Mikrofon ochilmadi"),
    "No microphone permission. Open Orb on the phone and allow it.": (
        "Нет разрешения на микрофон. Откройте Orb на телефоне и разрешите.",
        "Mikrofon ruxsati yo'q. Telefonda Orb'ni ochib ruxsat bering."),
    "Audio output error: {e}": ("Ошибка вывода звука: {e}", "Ovoz chiqarish xatosi: {e}"),
    "CLIPPING, lower the gain": ("ПЕРЕГРУЗ, уменьшите усиление", "OVOZ BUZILYAPTI, kuchaytirishni kamaytiring"),
    "Get VB-CABLE (free)": ("Скачать VB-CABLE (бесплатно)", "VB-CABLE ni yuklab olish (bepul)"),
    "No sound from the phone": ("Нет звука с телефона", "Telefondan ovoz kelmayapti"),
    "On this PC": ("На этом ПК", "Shu kompyuterda"),
    "Output": ("Выход", "Chiqish"),
    "Processing": ("Обработка", "Ishlov berish"),
    "Stereo (if the microphone supports it)": ("Стерео (если микрофон поддерживает)", "Stereo (mikrofon qo'llasa)"),
    "To use the phone as a microphone in other apps, install the free VB-CABLE driver, then restart Orb.": (
        "Чтобы использовать телефон как микрофон в других программах, установите бесплатный драйвер VB-CABLE и перезапустите Orb.",
        "Telefonni boshqa dasturlarda mikrofon sifatida ishlatish uchun bepul VB-CABLE drayverini o'rnating va Orb'ni qayta oching."),
    "Zoom, Telegram and other apps will see it as the \"CABLE Output\" microphone.": (
        "Zoom, Telegram и другие программы увидят его как микрофон «CABLE Output».",
        "Zoom, Telegram va boshqa dasturlar uni \"CABLE Output\" mikrofoni sifatida ko'radi."),
    "Video (balanced)": ("Видео (сбалансировано)", "Video (muvozanatli)"),
    "Standard": ("Стандарт", "Oddiy"),
    "Voice": ("Голос", "Ovoz (nutq)"),
    "Raw (no processing)": ("Без обработки", "Xom (ishlovsiz)"),
}