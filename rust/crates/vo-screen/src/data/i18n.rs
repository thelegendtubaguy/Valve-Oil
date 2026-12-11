//! VO screen display language. Only callers that draw Valve Oil-owned copy use this catalog.

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Language {
    #[default]
    English,
    Russian,
}

impl Language {
    pub fn select<'a>(self, english: &'a str, russian: &'a str) -> &'a str {
        match self {
            Language::English => english,
            Language::Russian => russian,
        }
    }

    pub fn id(self) -> &'static str {
        match self {
            Language::English => "en",
            Language::Russian => "ru",
        }
    }

    pub fn label(self, language: Language) -> &'static str {
        match (self, language) {
            (Language::English, Language::Russian) => "Английский",
            (Language::Russian, Language::Russian) => "Русский",
            (Language::English, _) => "English",
            (Language::Russian, _) => "Russian",
        }
    }

    pub fn from_value(value: &serde_json::Value) -> Language {
        match value.as_str() {
            Some("ru") => Language::Russian,
            _ => Language::English,
        }
    }
}

/// Russian copy for the shared controls and short owned labels. Unknown text is deliberately left alone: it can be a
/// printer name, filename, SSID, material name, identifier, or an external error.
pub fn text(language: Language, source: &str) -> &str {
    if language != Language::Russian {
        return source;
    }
    match source {
        "Home" => "Главная",
        "Files" => "Файлы",
        "Control" => "Управление",
        "Settings" => "Настройки",
        "Screen" => "Экран",
        "Updates" => "Обновления",
        "Network" => "Сеть",
        "Printer" => "Принтер",
        "About" => "О программе",
        "Brightness" => "Яркость",
        "Sleep when idle" => "Сон при простое",
        "Sleep during prints" => "Сон во время печати",
        "Screensaver" => "Заставка",
        "Touchscreen app" => "Приложение экрана",
        "Printer name" => "Имя принтера",
        "Accent color" => "Акцентный цвет",
        "Language" => "Язык",
        "Never" => "Никогда",
        "On" => "Вкл.",
        "Off" => "Выкл.",
        "Clock" => "Часы",
        "Logo" => "Логотип",
        "Gallery" => "Галерея",
        "Spools" => "Катушки",
        "Stats" => "Статистика",
        "Rain" => "Дождь",
        "Cancel" => "Отмена",
        "Set" => "Установить",
        "Done" => "Готово",
        "Close" => "Закрыть",
        "Back" => "Назад",
        "More" => "Ещё",
        "Fewer" => "Меньше",
        "Hide" => "Скрыть",
        "Try again" => "Повторить",
        "Write again" => "Записать снова",
        "Read tag" => "Считать метку",
        "Color" => "Цвет",
        "Scan" => "Сканировать",
        "Join" => "Подключиться",
        "Resume" => "Продолжить",
        "Resuming…" => "Возобновление…",
        "Pause" => "Пауза",
        "Tune" => "Настройка",
        "Print again" => "Повторить печать",
        "Cool down" => "Охладить",
        "Heat" => "Нагреть",
        "Heat to" => "Нагреть до",
        "Change to" => "Изменить на",
        "Turn off after" => "Выключить через",
        "Presets" => "Профили",
        "Loaded" => "Загружено",
        "Last print" => "Последняя печать",
        "Fans" => "Вентиляторы",
        "Move" => "Движение",
        "Material" => "Материал",
        "All" => "Все оси",
        "Motors off" => "Отключить двигатели",
        "Unhomed" => "Без базирования",
        "Step mm" => "Шаг, мм",
        "Auxiliary fan" => "Вспомогательный вентилятор",
        "Chamber exhaust fan" => "Вытяжной вентилятор камеры",
        "Exhaust fan" => "Вытяжной вентилятор",
        "All fans off" => "Выключить все вентиляторы",
        "Extruder" => "Экструдер",
        "Move without homing" => "Движение без базирования",
        "Move without homing?" => "Двигаться без базирования?",
        "Unhomed axes will move with no limits, so the toolhead can hit the frame and the bed can hit the nozzle. After each move the motors switch off, so every axis needs homing again before printing." => {
            "Оси без базирования движутся без контроля границ: печатающая головка может удариться о раму, а стол — о сопло. После каждого движения двигатели отключаются, поэтому перед печатью потребуется заново базировать все оси."
        }
        "Turn off the heaters?" => "Выключить нагреватели?",
        "The printer is busy. Turning off the heaters may result in a failed print." => {
            "Принтер занят. Выключение нагревателей может испортить печать."
        }
        "mm/s" => "мм/с",
        "mm" => "мм",
        "s" => "с",
        "fps" => "кадр/с",
        "at" => "при",
        "Reverse" => "Реверс",
        "Keep going" => "Продолжить",
        "Stop" => "Стоп",
        "Keep printing" => "Продолжить печать",
        // The power-loss resume, as VO UI's `home.power_loss` words it.
        "Print interrupted" => "Печать прервана",
        "Resume print" => "Продолжить печать",
        "Discard" => "Не продолжать",
        "Resume this print?" => "Продолжить эту печать?",
        "Discard this print?" => "Не продолжать эту печать?",
        "Load filament first" => "Сначала загрузите филамент",
        "Check that the part is still on the bed and nothing is in the way of the toolhead." => {
            "Проверьте, что деталь всё ещё на столе и ничто не мешает печатающей головке."
        }
        "The printer can't resume this print now. Wait until Klipper is ready and no print is running or paused." => {
            "Принтер не может продолжить эту печать сейчас. Дождитесь, когда Klipper будет готов и ни одна печать не будет идти или стоять на паузе."
        }
        "Cancel print" => "Отменить печать",
        "Leave out" => "Исключить",
        "Keep it" => "Оставить",
        "Accept" => "Принять",
        "Pause at layer" => "Пауза на слое",
        "Pause at next layer" => "Пауза на следующем слое",
        "Pause at layer number" => "Пауза на указанном слое",
        "Objects" => "Объекты",
        "Firmware restart" => "Перезапустить прошивку",
        "Restart Klipper" => "Перезапустить Klipper",
        "Automatic updates" => "Автообновления",
        "Experimental updates" => "Экспериментальные обновления",
        "Check now" => "Проверить сейчас",
        "Uninstall Valve Oil" => "Удалить Valve Oil",
        "Time zone" => "Часовой пояс",
        "From time zone" => "По часовому поясу",
        "From time zone (12-hour)" => "По часовому поясу (12 часов)",
        "From time zone (24-hour)" => "По часовому поясу (24 часа)",
        "space" => "пробел",
        "Temperatures" => "Температуры",
        "Last 10 minutes" => "Последние 10 минут",
        "this week" => "на этой неделе",
        "Valve Oil" => "Valve Oil",
        "QIDI firmware" => "Прошивка QIDI",
        "Host name" => "Имя хоста",
        "VO screen" => "Экран VO",
        "QIDI's app" => "Приложение QIDI",
        "English" => "Английский",
        "Russian" => "Русский",
        "Printing" => "Печать",
        "Paused" => "Пауза",
        "Starting" => "Запуск",
        "Finished" => "Завершено",
        "Cancelled" => "Отменено",
        "Heating" => "Нагрев",
        "Cooling" => "Охлаждение",
        "Warming" => "Нагрев",
        "Ready" => "Готово",
        "Error" => "Ошибка",
        "Retry" => "Повторить",
        "Continue" => "Продолжить",
        "Start" => "Запустить",
        "Preheat" => "Преднагрев",
        "Emergency stop" => "Аварийная остановка",
        "Motors off when idle" => "Отключать двигатели при простое",
        "External spool load tune" => "Сигнал загрузки внешней катушки",
        "Light the RGB light while a load waits" => "Включать RGB-подсветку во время ожидания загрузки",
        "Continue after a runout" => "Продолжать, когда закончился филамент",
        "From another slot of the same filament type, in any color" => "С другого слота с тем же типом филамента, любого цвета",
        "Play" => "Воспроизвести",
        "Knock" => "Стук",
        "Heartbeat" => "Сердцебиение",
        "Morse" => "Морзе",
        "Clave" => "Клаве",
        "Sonar" => "Сонар",
        "Bounce" => "Отскок",
        "Timelapse" => "Таймлапс",
        "Capture" => "Съёмка",
        "Parking" => "Парковка",
        "Render" => "Рендер",
        "Reading the timelapse settings…" => "Чтение настроек таймлапса…",
        "The timelapse settings couldn't be read." => "Не удалось прочитать настройки таймлапса.",
        "Managed by your Moonraker configuration" => "Управляется настройками Moonraker",
        "Default camera" => "Камера по умолчанию",
        "Enabled" => "Включено",
        "Camera" => "Камера",
        "Mode" => "Режим",
        "Hyperlapse Cycle" => "Интервал гиперлапса",
        "Delay Compensation" => "Компенсация задержки",
        "Verbose Gcode" => "Подробный G-code",
        "Park Head" => "Парковать головку",
        "Park Position" => "Положение парковки",
        "Park Position X" => "Положение парковки по X",
        "Park Position Y" => "Положение парковки по Y",
        "Park Position Z-Hop" => "Подъём Z при парковке",
        "Park Travel Speed" => "Скорость парковки",
        "Park Time" => "Время парковки",
        "Use Firmware Retraction" => "Использовать ретракт прошивки",
        "Park Retraction Distance" => "Длина ретракта при парковке",
        "Park Retraction Speed" => "Скорость ретракта при парковке",
        "Park Extrude Distance" => "Длина подачи при парковке",
        "Park Extrude Speed" => "Скорость подачи при парковке",
        "Auto Render" => "Автоматический рендер",
        "Variable FPS" => "Переменная частота кадров",
        "Target Length" => "Целевая длительность",
        "Minimum Framerate" => "Минимальная частота кадров",
        "Maximum Framerate" => "Максимальная частота кадров",
        "Output Framerate" => "Частота кадров видео",
        "Constant Rate Factor" => "Постоянный коэффициент качества",
        "Duplicate last frames" => "Дублировать последние кадры",
        "Generate Thumbnail" => "Создать миниатюру",
        "Save Frames" => "Сохранять кадры",
        "Front Left" => "Спереди слева",
        "Front Right" => "Спереди справа",
        "Center" => "По центру",
        "Back Left" => "Сзади слева",
        "Back Right" => "Сзади справа",
        "Move X only" => "Двигать только X",
        "Move Y only" => "Двигать только Y",
        "Custom" => "Другое",
        "Layer Macro" => "Макрос слоя",
        "Hyperlapse" => "Гиперлапс",
        "Automatic" => "Автоматически",
        "12-hour" => "12-часовой",
        "24-hour" => "24-часовой",
        "Ethernet" => "Ethernet",
        "Wi-Fi" => "Wi‑Fi",
        "No answer" => "Нет ответа",
        "Not available right now." => "Сейчас недоступно.",
        "Can't switch right now." => "Сейчас нельзя переключить.",
        "No files here" => "Здесь нет файлов",
        "No prints yet" => "Печатей ещё нет",
        "No networks found" => "Сети не найдены",
        "No Box" => "Нет Box",
        "External spool" => "Внешняя катушка",
        "Use QIDI Box" => "Использовать QIDI Box",
        "Load" => "Загрузить",
        "Unload" => "Выгрузить",
        "Eject" => "Извлечь",
        "Cut" => "Отрезать",
        "Write tag" => "Записать метку",
        "Edit" => "Изменить",
        "Save" => "Сохранить",
        "Confirm" => "Подтвердить",
        "Yes" => "Да",
        "No" => "Нет",
        "Minutes" => "Минуты",
        "Hours" => "Часы",
        "Temperature" => "Температура",
        "Speed" => "Скорость",
        "Flow" => "Поток",
        "Z offset" => "Смещение Z",
        "Case light" => "Подсветка камеры",
        "Turn off when screen sleeps" => "Выключать при засыпании экрана",
        "Turn off case light on sleep" => "Выключать подсветку во сне",
        "Check for updates" => "Проверить обновления",
        "Update now" => "Обновить сейчас",
        "Installing" => "Установка",
        "Uninstall" => "Удалить",
        "This week" => "На этой неделе",
        "BOX IS WORKING" => "БОКС РАБОТАЕТ",
        "Ending" => "Завершение",
        "Holds until you turn it off." => "Работает, пока вы не выключите.",
        "Turn off" => "Выключить",
        "Confirming…" => "Подтверждение…",
        "I understand" => "Понятно",
        "Print from the external spool" => "Печать с внешней катушки",
        "Filament is loaded from the external spool" => "Филамент загружен с внешней катушки",
        "The toolhead has filament and the Box hub is empty. Print every filament from the external spool, or cancel the print." => {
            "В печатающей головке есть филамент, а разветвитель Box пуст. Печатайте все материалы с внешней катушки либо отмените печать."
        }
        "Stop the printer now?" => "Остановить принтер сейчас?",
        "Cancel this print?" => "Отменить эту печать?",
        "USB drive" => "USB-накопитель",
        "Install from USB drive" => "Установить с USB-накопителя",
        "Checking the drive…" => "Проверка накопителя…",
        "Bed mesh" => "Сетка стола",
        "For this print only. The printer's settings stay as they are." => {
            "Только для этой печати. Настройки принтера не изменятся."
        }
        "Folders" => "Папки",
        "Sort files" => "Сортировка файлов",
        "Newest" => "Сначала новые",
        "Name" => "Имя",
        "Print time" => "Время печати",
        "New" => "Новое",
        "Printed" => "Напечатано",
        "Failed" => "Ошибка",
        "Ended" => "Завершено",
        "Folder" => "Папка",
        "Loading…" => "Загрузка…",
        "Offline" => "Не в сети",
        "Klipper startup" => "Запуск Klipper",
        "Klipper error" => "Ошибка Klipper",
        "Klipper shutdown" => "Klipper остановлен",
        "Klipper disconnected" => "Klipper отключён",
        "Klipper is starting…" => "Klipper запускается…",
        "Klipper stopped" => "Klipper остановлен",
        "Klipper reported an error" => "Klipper сообщил об ошибке",
        "Klipper isn’t running" => "Klipper не работает",
        "The printer can be used once Klipper is ready." => "Принтером можно будет пользоваться, когда Klipper будет готов.",
        "The printer won't move or heat until Klipper restarts." => {
            "До перезапуска Klipper принтер не будет двигаться или нагреваться."
        }
        "Box busy" => "Box занят",
        "RGB effect" => "Эффект RGB",
        "Holding" => "Держит",
        "Steady" => "Стабильно",
        "Completed" => "Завершено",
        "Nothing loaded" => "Филамент не загружен",
        "Unknown filament" => "Неизвестный филамент",
        "Aux" => "Доп.",
        "Exhaust" => "Вытяжка",
        "Part" => "Модель",
        "Aux fan" => "Доп. обдув",
        "Part fan" => "Обдув модели",
        "Time" => "Время",
        "Filament" => "Филамент",
        "Layer" => "Слой",
        "Slicer" => "Слайсер",
        "Starting…" => "Запуск…",
        "Start print" => "Начать печать",
        "Filament source" => "Источник филамента",
        "External" => "Внешняя",
        "Not set" => "Не задано",
        "Polar cooler" => "Боковой охладитель",
        "Nozzle" => "Сопло",
        "Bed" => "Стол",
        "Brand" => "Бренд",
        "Chamber" => "Камера",
        "Top" => "Верх",
        "Up" => "Вверх",
        "Down" => "Вниз",
        "Bottom" => "Низ",
        "Retract" => "Втянуть",
        "Extrude" => "Выдавить",
        "No homing" => "Без базирования",
        "Target" => "Цель",
        "Lights" => "Свет",
        "No fans" => "Вентиляторов нет",
        "No lights" => "Источников света нет",
        "Waiting…" => "Ожидание…",
        "Heating the bed" => "Нагрев стола",
        "Heating the chamber" => "Нагрев камеры",
        "Homing" => "Базирование",
        "Loading filament" => "Загрузка филамента",
        "Cleaning the nozzle" => "Очистка сопла",
        "Leveling" => "Выравнивание",
        "Homing Z" => "Базирование Z",
        "Heating and prime line" => "Нагрев и линия прочистки",
        "Adaptive" => "Адаптивная",
        "Empty" => "Пусто",
        "Unknown" => "Неизвестно",
        "At hub" => "У разветвителя",
        "Reading tag" => "Чтение метки",
        "Reading RFID…" => "Чтение RFID…",
        "Choose a filament" => "Выберите филамент",
        "Current layer" => "Текущий слой",
        "Printing now" => "Печатается",
        "Left out" => "Исключено",
        "Join network" => "Подключиться к сети",
        "Scanning…" => "Поиск…",
        "Connecting…" => "Подключение…",
        "Connected" => "Подключено",
        "Disconnected" => "Отключено",
        "Retry scan" => "Повторить поиск",
        "Tap to wake" => "Коснитесь экрана",
        "Install" => "Установить",
        "Finish" => "Завершить",
        "Reconnecting…" => "Переподключение…",
        "Update complete" => "Обновление завершено",
        "Update failed" => "Ошибка обновления",
        "Automatic updates are on" => "Автообновления включены",
        "Automatic updates are off" => "Автообновления выключены",
        "Check again" => "Проверить снова",
        "Switch" => "Переключить",
        "A Box slot loads through the Box hub, so its tube has to reach the toolhead." => {
            "Филамент из ячейки Box проходит через разветвитель, поэтому трубка должна доходить до печатающей головки."
        }
        "A motor slipped" => "Двигатель пропустил шаги",
        "A print is running. Start this one after it finishes." => {
            "Идёт печать. Запустите это задание после её завершения."
        }
        "Automatic reload is off" => "Автоматическая перезагрузка выключена",
        "Choose a Box slot or the external spool for every filament." => {
            "Для каждого филамента выберите ячейку Box или внешнюю катушку."
        }
        "Command" => "Команда",
        "Cutting filament" => "Обрезка филамента",
        "External spool filament" => "Филамент внешней катушки",
        "External · loaded" => "Внешняя · загружена",
        "External · not loaded" => "Внешняя · не загружена",
        "Extrude speed" => "Скорость подачи",
        "Filament is fed from this slot, so the Box can’t turn the spool. Turn it slowly backward by hand for up to a minute." => {
            "Филамент подаётся из этой ячейки, поэтому Box не может вращать катушку. Медленно вращайте её назад вручную не более минуты."
        }
        "Gripping the external spool's filament" => "Захват филамента внешней катушки",
        "If the spool has a tag on the other side, flip it over before writing again." => {
            "Если с другой стороны катушки есть метка, переверните катушку перед повторной записью."
        }
        "Klipper reports no lights Valve Oil controls." => "Klipper не сообщает об источниках света, которыми может управлять Valve Oil.",
        "Loading and unloading are unavailable while printing." => "Загрузка и выгрузка недоступны во время печати.",
        "Loading and unloading need the toolhead filament sensor, which Klipper isn’t reporting." => {
            "Для загрузки и выгрузки нужен датчик филамента в печатающей головке, но Klipper не сообщает о нём."
        }
        "Measure the print’s area" => "Измерить область печати",
        "New spool" => "Новая катушка",
        "Next layer" => "Следующий слой",
        "No QIDI Box is connected." => "QIDI Box не подключён.",
        "No auto-reload backup" => "Без резерва автозагрузки",
        "No filament is detected at the toolhead. Load the external spool before printing." => {
            "Печатающая головка не обнаруживает филамент. Загрузите внешнюю катушку перед печатью."
        }
        "No files yet. Send one from your slicer." => "Файлов ещё нет. Отправьте файл из слайсера.",
        "No folders yet." => "Папок ещё нет.",
        "No matching filament is loaded in the Box." => "В Box не загружен подходящий филамент.",
        "No presets yet. Add them in Valve Oil UI’s Temperatures card." => {
            "Профилей ещё нет. Добавьте их в карточке «Температуры» интерфейса Valve Oil."
        }
        "No tag came past the reader." => "Метка не прошла мимо считывателя.",
        "Off only" => "Только выключение",
        "Push its filament in when the nozzle is hot" => "Вставьте филамент после нагрева сопла",
        "Push the external spool's filament into the toolhead until the extruder grips it. Loading carries on by itself once the toolhead sensor detects it." => {
            "Вставляйте филамент внешней катушки в печатающую головку, пока экструдер не захватит его. После срабатывания датчика загрузка продолжится автоматически."
        }
        "QIDI's own status light. It breathes while idle and fills with the print's progress. Another effect replaces it until you pick Printer status again." => {
            "Штатная индикация QIDI: плавно пульсирует в простое и заполняется по мере печати. Другой эффект заменит её, пока вы снова не выберете состояние принтера."
        }
        "Retry runs the step again; Stop ends the Box operation." => {
            "«Повторить» снова выполняет шаг, «Стоп» завершает операцию Box."
        }
        "Retry runs the step again; Stop ends the operation." => {
            "«Повторить» снова выполняет шаг, «Стоп» завершает операцию."
        }
        "Same filament" => "Тот же филамент",
        "Set from the spool’s tag" => "Задано по метке катушки",
        "Tag not written." => "Метка не записана.",
        "Tag written and checked." => "Метка записана и проверена.",
        "Temp step" => "Шаг температуры",
        "The Box couldn't reload" => "Box не смог перезагрузить филамент",
        "The Box reads a tag only on the side of the spool facing the reader. If the tag is on the other side, turn the spool over and try again." => {
            "Box считывает метку только со стороны катушки, обращённой к считывателю. Если метка с другой стороны, переверните катушку и повторите."
        }
        "The Box turns the spool backward until its tag comes past the reader, about one turn at most." => {
            "Box вращает катушку назад, пока метка не пройдёт мимо считывателя — не более одного оборота."
        }
        "The QIDI Box is off. Turn it on from the Box tab." => "QIDI Box выключен. Включите его на вкладке Box.",
        "The QIDI Box stopped" => "QIDI Box остановился",
        "The external spool ran out" => "Филамент на внешней катушке закончился",
        "The filament list qidi_filament_config/filament-0.4.json lists no filaments. Check it is valid JSON, then restart the printer." => {
            "В списке qidi_filament_config/filament-0.4.json нет филаментов. Проверьте правильность JSON и перезапустите принтер."
        }
        "The print paused itself" => "Печать приостановлена автоматически",
        "The tag didn’t read back as written; it may have moved away mid-write." => {
            "Проверка записанной метки не удалась: возможно, она сместилась во время записи."
        }
        "The tag moved away before it could be written; trying again as it comes past." => {
            "Метка сместилась до записи; следующая попытка начнётся, когда она снова пройдёт мимо считывателя."
        }
        "This folder is empty." => "Эта папка пуста.",
        "Turn the spool slowly backward by hand…" => "Медленно вращайте катушку назад вручную…",
        "Turning the spool to find its tag…" => "Катушка вращается для поиска метки…",
        "USB" => "USB",
        "Waiting for filament at the toolhead" => "Ожидание филамента у печатающей головки",
        "Wiping nozzle" => "Очистка сопла",
        "Working…" => "Выполняется…",
        "Z step" => "Шаг Z",
        "humidity" => "влажность",
        "in the Box" => "в Box",
        "left" => "осталось",
        "loaded" => "загружено",
        "not loaded" => "не загружено",
        "printed" => "напечатано",
        "the external spool" => "внешняя катушка",
        "external spool" => "внешняя катушка",
        "m" => "м",
        "mm³/s" => "мм³/с",
        "Step" => "Шаг",
        "Current" => "Текущая",
        "Not connected" => "Не подключено",
        "Dev build" => "Версия для разработки",
        "Newer" => "Новее",
        "Installed" => "Установлено",
        "Updating" => "Обновление",
        "Checking…" => "Проверка…",
        "Waiting to install" => "Ожидает установки",
        "Up to date" => "Обновления не требуются",
        "Continue the update" => "Продолжить обновление",
        "Open installer" => "Открыть установщик",
        "Open the USB installer?" => "Открыть установщик с USB-накопителя?",
        "Starting the USB installer" => "Запуск установщика с USB-накопителя",
        "The USB installer didn't start" => "Установщик с USB-накопителя не запустился",
        "The USB installer stopped before it started." => "Установщик с USB-накопителя остановился до запуска.",
        "Starting the update…" => "Запуск обновления…",
        "Picking up where the last attempt stopped." => "Продолжение с места остановки предыдущей попытки.",
        "Automatic update running…" => "Выполняется автоматическое обновление…",
        "The Valve Oil installer is running…" => "Работает установщик Valve Oil…",
        "Updating…" => "Обновление…",
        "The uninstall didn't finish" => "Удаление не завершено",
        "Valve Oil is uninstalled" => "Valve Oil удалён",
        "Uninstalling Valve Oil" => "Удаление Valve Oil",
        "Don't turn the printer off until it finishes." => "Не выключайте принтер до завершения.",
        "Don't turn the printer off. Klipper and Moonraker restart during the uninstall, and QIDI's touchscreen app takes this screen back when it's done." => {
            "Не выключайте принтер. Во время удаления Klipper и Moonraker перезапустятся, а после завершения приложение QIDI вернёт себе сенсорный экран."
        }
        "Its log, under Installer logs on Valve Oil UI's Updates screen, says what went wrong and what state the printer was left in." => {
            "Причина ошибки и итоговое состояние принтера указаны в журнале установщика на экране обновлений Valve Oil UI."
        }
        "The check for updates didn't finish." => "Проверка обновлений не завершена.",
        "The last check for updates failed." => "Последняя проверка обновлений завершилась ошибкой.",
        " Continue it with Update now or by running the Valve Oil installer." => {
            " Продолжите через «Обновить сейчас» или запустите установщик Valve Oil."
        }
        " Finish it with Update now or by running the Valve Oil installer." => {
            " Завершите через «Обновить сейчас» или запустите установщик Valve Oil."
        }
        "Waiting for the printer to answer. It restarts its services while it updates." => {
            "Ожидание ответа принтера. Во время обновления его службы перезапускаются."
        }
        "Waiting for the printer to answer. It restarts its services while it updates, so this is expected." => {
            "Ожидание ответа принтера. Во время обновления его службы перезапускаются — это нормально."
        }
        "Valve Oil's update status isn't available on this printer." => "Состояние обновлений Valve Oil недоступно на этом принтере.",
        "Valve Oil is updating." => "Valve Oil обновляется.",
        "Loading Valve Oil's status…" => "Загрузка состояния Valve Oil…",
        "Also undo the OS optimizations" => "Также отменить оптимизации ОС",
        "Puts back QIDI's settings for swap, the CPU, storage, package sources, and the services Valve Oil turned off. If that needs a restart, the printer restarts when the uninstall finishes." => {
            "Восстанавливает настройки QIDI для файла подкачки, процессора, накопителя, источников пакетов и отключённых Valve Oil служб. Если потребуется перезапуск, принтер перезапустится после удаления."
        }
        "Try the VO screen again?" => "Снова запустить экран VO?",
        "QIDI's app stops and the VO screen starts again. If it stops again, QIDI's app comes back." => {
            "Приложение QIDI остановится, а экран VO запустится снова. Если он снова остановится, вернётся приложение QIDI."
        }
        "Use QIDI's app?" => "Использовать приложение QIDI?",
        "The touchscreen goes blank for a few seconds while the VO screen stops and QIDI's app starts. You can switch back in Valve Oil UI → Settings → Touchscreen." => {
            "Экран погаснет на несколько секунд, пока экран VO останавливается и запускается приложение QIDI. Вернуться можно в Valve Oil UI → Настройки → Сенсорный экран."
        }
        "Use the VO screen?" => "Использовать экран VO?",
        "The touchscreen goes blank for a few seconds while QIDI's app stops and the VO screen starts." => {
            "Экран погаснет на несколько секунд, пока приложение QIDI останавливается и запускается экран VO."
        }
        "Switching the touchscreen…" => "Переключение сенсорного экрана…",
        "This printer has no Wi-Fi adapter." => "В принтере нет адаптера Wi-Fi.",
        "This printer's Valve Oil doesn't list networks. Update Valve Oil to see them here." => {
            "Установленная на принтере версия Valve Oil не показывает список сетей. Обновите Valve Oil, чтобы увидеть их здесь."
        }
        "Looking for networks…" => "Поиск сетей…",
        "The printer didn't find any Wi-Fi networks." => "Принтер не нашёл сети Wi-Fi.",
        "Scan to see the networks the printer can reach." => "Запустите поиск доступных принтеру сетей.",
        "Klipper reports no fans Valve Oil sets." => "Klipper не сообщает о вентиляторах, которыми может управлять Valve Oil.",
        "No presets yet. Add them in VO UI's Settings." => "Профилей ещё нет. Добавьте их в настройках VO UI.",
        "Its filament ran out at the toolhead. Load the external spool, then resume." => {
            "Филамент закончился у печатающей головки. Загрузите внешнюю катушку и продолжите печать."
        }
        "A Box slot ran out and the automatic reload didn't load another slot. Load a spool, then resume." => {
            "Филамент в ячейке Box закончился, а автозагрузка не смогла загрузить другую ячейку. Загрузите катушку и продолжите печать."
        }
        "The toolhead may be off position. Resume homes X and Y first." => {
            "Положение печатающей головки могло сбиться. Перед продолжением будут заново базированы оси X и Y."
        }
        "The print file or a macro paused it, as for a filament change. Resume when you're ready." => {
            "Печать приостановлена файлом или макросом, например для смены филамента. Продолжите, когда будете готовы."
        }
        "Your probe Z offset was reset" => "Смещение Z датчика сброшено",
        "Prints won't start until you confirm." => "Печать не запустится, пока вы не подтвердите это.",
        "Printer status" => "Состояние принтера",
        "Solid" => "Постоянный",
        "Breathe" => "Пульсация",
        "Comet" => "Комета",
        "Spread" => "Расхождение",
        "Flash" => "Вспышки",
        "Breathing" => "Пульсация",
        "Rainbow" => "Радуга",
        "Chase" => "Бегущий огонь",
        "Slow" => "Медленно",
        "Normal" => "Обычно",
        "Fast" => "Быстро",
        "Same as" => "Как в слоте",
        "In use" => "Используются",
        "No color" => "Без цвета",
        "Support" => "Поддержка",
        // Filament colors (VO UI's `box.colors.*`).
        "Burgundy" => "Бордовый",
        "Red" => "Красный",
        "Coral" => "Коралловый",
        "Orange" => "Оранжевый",
        "Copper" => "Медный",
        "Brown" => "Коричневый",
        "Gold" => "Золотой",
        "Yellow" => "Жёлтый",
        "Lime" => "Лаймовый",
        "Olive" => "Оливковый",
        "Neon green" => "Неоново-зелёный",
        "Green" => "Зелёный",
        "Teal" => "Бирюзовый",
        "Petrol" => "Петроль",
        "Sky blue" => "Небесно-голубой",
        "Blue" => "Синий",
        "Navy" => "Тёмно-синий",
        "Violet" => "Фиолетовый",
        "Purple" => "Пурпурный",
        "Magenta" => "Маджента",
        "Pink" => "Розовый",
        "Rose" => "Пыльно-розовый",
        "Pastel yellow" => "Пастельно-жёлтый",
        "Pastel green" => "Пастельно-зелёный",
        "Mint" => "Мятный",
        "Baby blue" => "Нежно-голубой",
        "Lavender" => "Лавандовый",
        "Pastel pink" => "Пастельно-розовый",
        "Beige" => "Бежевый",
        "Tan" => "Песочный",
        "Dark brown" => "Тёмно-коричневый",
        "White" => "Белый",
        "Light gray" => "Светло-серый",
        "Gray" => "Серый",
        "Charcoal" => "Графитовый",
        "Black" => "Чёрный",
        "#+=" => "#+=",
        "123" => "123",
        "−" => "−",
        "+" => "+",
        _ => source,
    }
}

pub fn plural(n: u64, one: &'static str, few: &'static str, many: &'static str) -> &'static str {
    let rem100 = n % 100;
    if (11..=14).contains(&rem100) {
        many
    } else {
        match n % 10 {
            1 => one,
            2..=4 => few,
            _ => many,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn language_defaults_and_russian_forms() {
        assert_eq!(Language::from_value(&serde_json::json!("bad")), Language::English);
        assert_eq!(Language::from_value(&serde_json::json!("ru")), Language::Russian);
        assert_eq!(text(Language::Russian, "Settings"), "Настройки");
        assert_eq!(text(Language::Russian, "External spool load tune"), "Сигнал загрузки внешней катушки");
        assert_eq!(text(Language::Russian, "Park Position"), "Положение парковки");
        assert_eq!(text(Language::Russian, "Layer Macro"), "Макрос слоя");
        assert_eq!(text(Language::Russian, "Workshop"), "Workshop");
        assert_eq!(plural(1, "минута", "минуты", "минут"), "минута");
        assert_eq!(plural(2, "минута", "минуты", "минут"), "минуты");
        assert_eq!(plural(5, "минута", "минуты", "минут"), "минут");
        assert_eq!(plural(11, "минута", "минуты", "минут"), "минут");
    }
}
