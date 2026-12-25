"""Texts shown to people. The service sends keys; the client translates them."""

import os
import re

ENGLISH = {
    "off": "Off",
    "switching": "Switching…",
    "starting": "Starting…",
    "usb_cable": "Connect the Deck to your PC with a USB-C cable",
    "usb_connected": "Connected to your PC over USB",
    "usb_waiting": "Waiting for the PC",
    "usb_busy": "The USB port is used by another gadget",
    "usb_unsupported": "Set USB Dual Role Device to DRD in the Deck's BIOS",
    "usb_error": "USB error: {detail}",
    "bt_connected": "Connected to your PC over Bluetooth",
    "bt_pairing": "On your PC, add the Bluetooth device “{name}” ({seconds} s)",
    "bt_waiting": "Waiting for your paired PC",
    "bt_restarting": "Restarting Bluetooth…",
    "finding": "Your PC is looking for this controller",
    "bt_no_adapter": "Bluetooth is missing or turned off",
    "bt_power": "Bluetooth does not turn on: {detail}",
    "need_bluetooth": "Turn on Bluetooth first",
    "deck_missing": "The Deck's built-in controller was not found",
    "no_service": "The background service is not running ({detail})",
    "bad_request": "Unknown command",
    "error": "Error",
    "raw": "{detail}",
    "ui_choose": "How do you want to connect?",
    "ui_usb": "USB cable",
    "ui_off": "Turn off",
    "ui_pair": "Pair a new PC",
    "ui_release": "Hold STEAM + ••• for 3 seconds to take the controls back",
    "ui_select": "Select",
    "ui_exit": "Exit",
    "steam_added": "Added to your Steam library",
    "steam_failed": "Add the app to Steam yourself: right-click it in the menu, Add to Steam",
    "ui_grip": "Holding the grips",
    "ui_grip_sticks": "When touched",
    "ui_grip_always": "Always",
    "ui_grip_off": "Never",
    "ui_start": "When the app opens",
    "ui_start_off": "Wait for a choice",
    "ui_start_last": "Connect as last time",
    "ui_idle": "Turn off if unused",
    "ui_dim": "Screen off if untouched",
    "ui_never": "Never",
    "ui_minutes": "After {n} min",
    "ui_brightness": "Brightness",
    "ui_dark": "Turn the screen off",
    "ui_wake": "Touch it to wake it",
    "ui_left": "{h} h {m} min left",
}

_KEYS = tuple(ENGLISH)
_TEXTS = {
    "ru": """Выключено|Переключение…|Запуск…|Подключите Deck к ПК кабелем USB-C
Подключено к ПК по USB|Ожидание ПК|USB-порт занят другим устройством
Включите в BIOS: USB Dual Role Device = DRD|Ошибка USB: {detail}
Подключено к ПК по Bluetooth|На ПК добавьте Bluetooth-устройство «{name}» ({seconds} с)
Ожидание сопряжённого ПК|Перезапуск Bluetooth…|ПК ищет этот контроллер|Bluetooth не найден или выключен
Bluetooth не включается: {detail}|Сначала включите Bluetooth
Встроенный контроллер Deck не найден|Фоновая служба не запущена ({detail})
Неизвестная команда|Ошибка|{detail}|Как подключиться?|USB-кабель|Выключить
Сопряжение с новым ПК|Удерживайте STEAM + ••• 3 секунды, чтобы вернуть управление
Выбрать|Выход|Добавлено в библиотеку Steam
Добавьте приложение в Steam сами: правый щелчок в меню, «Добавить в Steam»
Обхват рукояток|При касании|Всегда|Никогда
При запуске приложения|Ждать выбора|Как в прошлый раз
Отключать при простое|Гасить экран без касаний|Никогда|Через {n} мин
Яркость|Погасить экран|Коснитесь, чтобы включить|Ещё {h} ч {m} мин""",
    "uk": """Вимкнено|Перемикання…|Запуск…|Підключіть Deck до ПК кабелем USB-C
Підключено до ПК через USB|Очікування ПК|USB-порт зайнятий іншим пристроєм
Увімкніть у BIOS: USB Dual Role Device = DRD|Помилка USB: {detail}
Підключено до ПК через Bluetooth|На ПК додайте Bluetooth-пристрій «{name}» ({seconds} с)
Очікування сполученого ПК|Перезапуск Bluetooth…|ПК шукає цей контролер|Bluetooth не знайдено або вимкнено
Bluetooth не вмикається: {detail}|Спершу увімкніть Bluetooth
Вбудований контролер Deck не знайдено|Фонова служба не запущена ({detail})
Невідома команда|Помилка|{detail}|Як підключитися?|USB-кабель|Вимкнути
Сполучити новий ПК|Утримуйте STEAM + ••• 3 секунди, щоб повернути керування
Вибрати|Вихід|Додано до бібліотеки Steam
Додайте застосунок у Steam самостійно: клацніть правою кнопкою в меню, «Додати до Steam»
Обхват руків’їв|При дотику|Завжди|Ніколи
Під час запуску застосунку|Чекати на вибір|Як минулого разу
Вимикати під час простою|Гасити екран без дотиків|Ніколи|Через {n} хв
Яскравість|Погасити екран|Торкніться, щоб увімкнути|Ще {h} год {m} хв""",
    "pl": """Wyłączone|Przełączanie…|Uruchamianie…|Podłącz Decka do komputera kablem USB-C
Połączono z komputerem przez USB|Oczekiwanie na komputer|Port USB jest zajęty przez inne urządzenie
Ustaw w BIOS-ie: USB Dual Role Device = DRD|Błąd USB: {detail}
Połączono z komputerem przez Bluetooth|Na komputerze dodaj urządzenie Bluetooth „{name}” ({seconds} s)
Oczekiwanie na sparowany komputer|Ponowne uruchamianie Bluetooth…|Komputer szuka tego kontrolera|Brak Bluetooth lub jest wyłączony
Nie można włączyć Bluetooth: {detail}|Najpierw włącz Bluetooth
Nie znaleziono wbudowanego kontrolera Decka|Usługa w tle nie działa ({detail})
Nieznane polecenie|Błąd|{detail}|Jak chcesz się połączyć?|Kabel USB|Wyłącz
Sparuj nowy komputer|Przytrzymaj STEAM + ••• przez 3 sekundy, aby odzyskać sterowanie
Wybierz|Wyjdź|Dodano do biblioteki Steam
Dodaj aplikację do Steam samodzielnie: kliknij ją prawym przyciskiem w menu, „Add to Steam”
Trzymanie uchwytów|Przy dotyku|Zawsze|Nigdy
Po otwarciu aplikacji|Czekaj na wybór|Połącz jak ostatnio
Wyłącz, gdy nieużywany|Wygaś ekran bez dotyku|Nigdy|Po {n} min
Jasność|Wygaś ekran|Dotknij, aby włączyć|Zostało {h} godz. {m} min""",
    "de": """Aus|Wird umgeschaltet…|Wird gestartet…|Verbinde das Deck per USB-C-Kabel mit dem PC
Per USB mit dem PC verbunden|Warten auf den PC|Der USB-Anschluss wird bereits verwendet
Stelle im BIOS USB Dual Role Device auf DRD|USB-Fehler: {detail}
Per Bluetooth mit dem PC verbunden|Füge am PC das Bluetooth-Gerät „{name}“ hinzu ({seconds} s)
Warten auf den gekoppelten PC|Bluetooth wird neu gestartet…|Dein PC sucht diesen Controller|Bluetooth fehlt oder ist ausgeschaltet
Bluetooth lässt sich nicht einschalten: {detail}|Schalte zuerst Bluetooth ein
Der eingebaute Controller des Decks wurde nicht gefunden|Der Hintergrunddienst läuft nicht ({detail})
Unbekannter Befehl|Fehler|{detail}|Wie möchtest du dich verbinden?|USB-Kabel|Ausschalten
Neuen PC koppeln|Halte STEAM + ••• 3 Sekunden, um die Steuerung zurückzuholen
Auswählen|Beenden|Zur Steam-Bibliothek hinzugefügt
Füge die App selbst zu Steam hinzu: Rechtsklick im Menü, „Zu Steam hinzufügen“
Griffe gehalten|Bei Berührung|Immer|Nie
Beim Öffnen der App|Auf Auswahl warten|Wie zuletzt verbinden
Aus bei Nichtgebrauch|Bildschirm aus ohne Berührung|Nie|Nach {n} min
Helligkeit|Bildschirm ausschalten|Zum Einschalten berühren|Noch {h} h {m} min""",
    "fr": """Désactivé|Changement…|Démarrage…|Reliez le Deck au PC avec un câble USB-C
Connecté au PC en USB|En attente du PC|Le port USB est utilisé par un autre périphérique
Dans le BIOS, réglez USB Dual Role Device sur DRD|Erreur USB : {detail}
Connecté au PC en Bluetooth|Sur le PC, ajoutez l’appareil Bluetooth « {name} » ({seconds} s)
En attente du PC associé|Redémarrage du Bluetooth…|Votre PC cherche cette manette|Bluetooth absent ou désactivé
Impossible d’activer le Bluetooth : {detail}|Activez d’abord le Bluetooth
Manette intégrée du Deck introuvable|Le service en arrière-plan ne fonctionne pas ({detail})
Commande inconnue|Erreur|{detail}|Comment voulez-vous vous connecter ?|Câble USB|Désactiver
Associer un nouveau PC|Maintenez STEAM + ••• pendant 3 secondes pour reprendre les commandes
Choisir|Quitter|Ajouté à votre bibliothèque Steam
Ajoutez l’application à Steam vous-même : clic droit dans le menu, « Ajouter à Steam »
Poignées tenues|Au toucher|Toujours|Jamais
À l’ouverture de l’app|Attendre un choix|Connecter comme avant
Désactiver si inutilisé|Éteindre l’écran sans contact|Jamais|Après {n} min
Luminosité|Éteindre l’écran|Touchez pour rallumer|Encore {h} h {m} min""",
    "es": """Apagado|Cambiando…|Iniciando…|Conecta la Deck al PC con un cable USB-C
Conectado al PC por USB|Esperando al PC|Otro dispositivo está usando el puerto USB
En la BIOS, pon USB Dual Role Device en DRD|Error de USB: {detail}
Conectado al PC por Bluetooth|En el PC, añade el dispositivo Bluetooth «{name}» ({seconds} s)
Esperando al PC emparejado|Reiniciando Bluetooth…|Tu PC está buscando este mando|Bluetooth no está disponible o está apagado
No se puede encender Bluetooth: {detail}|Primero enciende Bluetooth
No se encontró el mando integrado de la Deck|El servicio en segundo plano no funciona ({detail})
Orden desconocida|Error|{detail}|¿Cómo quieres conectarte?|Cable USB|Apagar
Emparejar un PC nuevo|Mantén STEAM + ••• 3 segundos para recuperar los controles
Elegir|Salir|Añadido a tu biblioteca de Steam
Añade la aplicación a Steam tú mismo: clic derecho en el menú, «Añadir a Steam»
Agarre del mando|Al tocar|Siempre|Nunca
Al abrir la aplicación|Esperar tu elección|Conectar como antes
Apagar si no se usa|Apagar pantalla sin toques|Nunca|Tras {n} min
Brillo|Apagar la pantalla|Tócala para encenderla|Quedan {h} h {m} min""",
    "pt": """Desligado|Alternando…|Iniciando…|Conecte o Deck ao PC com um cabo USB-C
Conectado ao PC por USB|Aguardando o PC|A porta USB está em uso por outro dispositivo
Na BIOS, defina USB Dual Role Device como DRD|Erro de USB: {detail}
Conectado ao PC por Bluetooth|No PC, adicione o dispositivo Bluetooth “{name}” ({seconds} s)
Aguardando o PC pareado|Reiniciando o Bluetooth…|Seu PC está procurando este controle|Bluetooth ausente ou desligado
Não foi possível ligar o Bluetooth: {detail}|Ligue o Bluetooth primeiro
O controle integrado do Deck não foi encontrado|O serviço em segundo plano não está em execução ({detail})
Comando desconhecido|Erro|{detail}|Como você quer se conectar?|Cabo USB|Desligar
Parear um novo PC|Segure STEAM + ••• por 3 segundos para retomar os controles
Selecionar|Sair|Adicionado à sua biblioteca Steam
Adicione o aplicativo ao Steam manualmente: clique direito no menu, “Adicionar ao Steam”
Empunhaduras seguradas|Ao tocar|Sempre|Nunca
Ao abrir o aplicativo|Aguardar escolha|Conectar como antes
Desligar se não usado|Apagar tela sem toques|Nunca|Após {n} min
Brilho|Apagar a tela|Toque para ligar|Restam {h} h {m} min""",
    "zh": """已关闭|正在切换…|正在启动…|请用 USB-C 线将 Deck 连接到电脑
已通过 USB 连接到电脑|正在等待电脑|USB 端口正被其他设备使用
请在 BIOS 中将 USB Dual Role Device 设为 DRD|USB 错误：{detail}
已通过蓝牙连接到电脑|请在电脑上添加蓝牙设备“{name}”（{seconds} 秒）
正在等待已配对的电脑|正在重启蓝牙…|电脑正在寻找此控制器|蓝牙不可用或已关闭
无法打开蓝牙：{detail}|请先打开蓝牙
未找到 Deck 内置控制器|后台服务未运行（{detail}）
未知命令|错误|{detail}|选择连接方式|USB 线|关闭
配对新电脑|按住 STEAM + ••• 3 秒可收回控制
选择|退出|已添加到 Steam 库
请手动将应用添加到 Steam：在菜单中右键单击，选择“添加到 Steam”
握持手柄|触摸时|始终|从不
打开应用时|等待选择|按上次方式连接
闲置时关闭|无触摸时熄屏|从不|{n} 分钟后
亮度|关闭屏幕|触摸即可唤醒|剩余 {h} 小时 {m} 分钟""",
    "ja": """オフ|切り替え中…|起動中…|USB-C ケーブルで Deck を PC に接続してください
USB で PC に接続済み|PC を待っています|USB ポートは別の機器が使用中です
BIOS で USB Dual Role Device を DRD に設定してください|USB エラー: {detail}
Bluetooth で PC に接続済み|PC で Bluetooth デバイス「{name}」を追加してください（{seconds} 秒）
ペアリング済みの PC を待っています|Bluetooth を再起動中…|PCがこのコントローラーを探しています|Bluetooth がないか、オフになっています
Bluetooth をオンにできません: {detail}|先に Bluetooth をオンにしてください
Deck の内蔵コントローラーが見つかりません|バックグラウンドサービスが動作していません（{detail}）
不明なコマンド|エラー|{detail}|接続方法を選択|USB ケーブル|オフにする
新しい PC とペアリング|STEAM + ••• を 3 秒長押しすると操作を Deck に戻せます
選択|終了|Steam ライブラリに追加しました
アプリを手動で Steam に追加してください: メニューで右クリックし「Steam に追加」
グリップの保持|触れたとき|常に|しない
アプリを開いたとき|選択を待つ|前回と同じ方法で接続
未使用時にオフ|タッチがなければ画面オフ|しない|{n} 分後
明るさ|画面をオフにする|タッチで点灯します|残り {h} 時間 {m} 分""",
}
TEXTS = {"en": ENGLISH}
for _code, _text in _TEXTS.items():
    TEXTS[_code] = dict(zip(_KEYS, re.split(r"[|\n]", _text), strict=True))

# Steam's names for its interface languages
_STEAM = {"russian": "ru", "ukrainian": "uk", "polish": "pl", "german": "de", "french": "fr",
          "spanish": "es", "latam": "es", "portuguese": "pt", "brazilian": "pt",
          "schinese": "zh", "japanese": "ja"}


def message(key, **args):
    return {"key": key, "args": args}


class Problem(OSError):
    """An error with a text for the user."""

    def __init__(self, key, **args):
        super().__init__(ENGLISH[key].format(**args))
        self.message = message(key, **args)


def describe(error):
    return getattr(error, "message", None) or message("raw", detail=str(error) or repr(error))


def steam_language(home=None):
    try:
        path = os.path.join(home or os.path.expanduser("~"), ".steam/registry.vdf")
        with open(path, encoding="utf-8", errors="replace") as f:
            match = re.search(r'"language"\s+"(\w+)"', f.read(), re.IGNORECASE)
        return match and match.group(1).lower()
    except OSError:
        return None


def language(environ=os.environ, home=None):
    """The system's language: in game mode that is the one chosen in Steam."""
    if "gamescope" in environ.get("XDG_CURRENT_DESKTOP", "").lower() \
            or environ.get("SteamGamepadUI") or environ.get("GAMESCOPE_WAYLAND_DISPLAY"):
        steam = steam_language(home)
        if steam:
            return _STEAM.get(steam, "en")
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if environ.get(name):
            code = environ[name][:2].lower()
            return code if code in TEXTS else "en"
    return "en"


def text(key, lang="en", **args):
    if isinstance(key, dict):
        key, args = key["key"], key["args"]
    return TEXTS[lang].get(key, key).format(**args)
