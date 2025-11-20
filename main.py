import time
import threading
import cv2
import telebot
from flask import Flask, Response, render_template_string
from telebot import types
import config
import db_manager

# --- INTENTO DE IMPORTAR LIBRERÍAS DE HARDWARE ---
try:
    import spidev
    from gpiozero import Buzzer
    HARDWARE_AVAILABLE = True
except ImportError:
    print("ADVERTENCIA: Librerías de hardware (spidev, gpiozero) no encontradas. Ejecutando en modo simulación/prueba.")
    HARDWARE_AVAILABLE = False

# --- CONFIGURACIÓN GLOBAL ---
app = Flask(__name__)
bot = telebot.TeleBot(config.TELEGRAM_TOKEN)

# Estado del Sistema
current_viewers = 0
alarm_active = False
alarm_lock = threading.Lock()

# Hardware Setup
if HARDWARE_AVAILABLE:
    # Buzzer
    buzzer = Buzzer(config.PIN_BUZZER)
    
    # SPI para MCP3008
    spi = spidev.SpiDev()
    spi.open(config.SPI_CHANNEL, config.SPI_DEVICE)
    spi.max_speed_hz = 1350000
else:
    buzzer = None
    spi = None

# --- FUNCIONES DE HARDWARE ---
def read_adc(channel):
    """Lee el valor analógico del canal especificado del MCP3008."""
    if not HARDWARE_AVAILABLE:
        return 0 # Valor simulado
    
    adc = spi.xfer2([1, (8 + channel) << 4, 0])
    data = ((adc[1] & 3) << 8) + adc[2]
    return data

def get_gas_percentage():
    """Convierte el valor ADC a porcentaje."""
    val = read_adc(0) # Asumimos canal 0 para MQ-6
    percent = (val / config.GAS_ADC_MAX) * 100
    return percent

def activate_alarm():
    """Activa el buzzer y notifica."""
    global alarm_active
    with alarm_lock:
        if not alarm_active:
            alarm_active = True
            if HARDWARE_AVAILABLE:
                buzzer.on() # Sonido continuo o beep()
            
            # Capturar foto
            capture_snapshot()
            
            # Enviar alerta
            send_alert_to_all()
            
            db_manager.log_event("ALARM_TRIGGERED", f"Gas detectado: {get_gas_percentage():.1f}%")

def deactivate_alarm(user_name="Sistema"):
    """Desactiva el buzzer."""
    global alarm_active
    with alarm_lock:
        if alarm_active:
            alarm_active = False
            if HARDWARE_AVAILABLE:
                buzzer.off()
            
            db_manager.log_event("ALARM_STOPPED", f"Detenida por {user_name}")
            return True
    return False

def capture_snapshot():
    """Captura una foto de la cámara Tapo."""
    cap = cv2.VideoCapture(config.RTSP_URL)
    if cap.isOpened():
        ret, frame = cap.read()
        if ret:
            cv2.imwrite(config.SNAPSHOT_PATH, frame)
        cap.release()

# --- HILO A: MONITOREO DE SENSOR ---
def sensor_loop():
    print("Iniciando monitoreo de sensor...")
    while True:
        gas_level = get_gas_percentage()
        # print(f"Nivel de Gas: {gas_level:.1f}%") # Debug
        
        if gas_level > config.GAS_THRESHOLD_PERCENT:
            activate_alarm()
        
        time.sleep(1)

# --- HILO B: SERVIDOR WEB (FLASK) ---
def generate_frames():
    cap = cv2.VideoCapture(config.RTSP_URL)
    while True:
        success, frame = cap.read()
        if not success:
            break
        else:
            ret, buffer = cv2.imencode('.jpg', frame)
            frame = buffer.tobytes()
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')

@app.route('/')
def index():
    global current_viewers
    if current_viewers >= config.MAX_VIEWERS:
        return "<h1>Cupo lleno. Intente más tarde.</h1>"
    
    current_viewers += 1
    # Simple HTML template
    html = """
    <html>
        <head><title>Cámara de Seguridad - Gas LP</title></head>
        <body>
            <h1>Video en Vivo</h1>
            <img src="/video_feed" width="640" height="480">
            <p>Viendo ahora: {{ viewers }}</p>
        </body>
    </html>
    """
    return render_template_string(html, viewers=current_viewers)

@app.route('/video_feed')
def video_feed():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.teardown_request
def teardown(exception):
    global current_viewers
    # Nota: Esto es una aproximación simple. En producción real, 
    # el conteo de conexiones activas es más complejo con SSE/WebSockets.
    if current_viewers > 0:
        current_viewers -= 1

def run_flask():
    app.run(host='0.0.0.0', port=config.FLASK_PORT, debug=False, use_reloader=False)

# --- HILO C: TELEGRAM BOT ---
def send_alert_to_all():
    users = db_manager.get_all_users()
    photo = open(config.SNAPSHOT_PATH, 'rb') if os.path.exists(config.SNAPSHOT_PATH) else None
    
    markup = types.InlineKeyboardMarkup()
    btn_video = types.InlineKeyboardButton("Ver Video en Vivo", url=f"http://{config.TAPO_IP}:{config.FLASK_PORT}") # O URL pública
    btn_stop = types.InlineKeyboardButton("Desactivar Alarma", callback_data="stop_alarm")
    markup.add(btn_video, btn_stop)
    
    for user_id in users:
        try:
            bot.send_message(user_id, "🚨 ¡ALERTA DE GAS DETECTADA! 🚨\nNivel crítico alcanzado.", reply_markup=markup)
            if photo:
                photo.seek(0)
                bot.send_photo(user_id, photo)
        except Exception as e:
            print(f"Error enviando a {user_id}: {e}")
    
    if photo:
        photo.close()

@bot.message_handler(commands=['start'])
def send_welcome(message):
    # Auto-registro simple para demo (en prod, validar contraseña o ID)
    if db_manager.add_user(message.chat.id, message.from_user.username):
        bot.reply_to(message, "Bienvenido al Sistema de Seguridad de Gas. Has sido registrado.")
    else:
        bot.reply_to(message, "Ya estás registrado.")

@bot.message_handler(commands=['status'])
def send_status(message):
    level = get_gas_percentage()
    bot.reply_to(message, f"Estado del Sistema:\nNivel de Gas: {level:.1f}%\nAlarma Activa: {alarm_active}")

@bot.callback_query_handler(func=lambda call: call.data == "stop_alarm")
def callback_stop_alarm(call):
    user_name = call.from_user.username or call.from_user.first_name
    if deactivate_alarm(user_name):
        bot.answer_callback_query(call.id, "Alarma desactivada.")
        # Avisar a todos
        users = db_manager.get_all_users()
        for uid in users:
            bot.send_message(uid, f"✅ La alarma fue desactivada por {user_name}.")
    else:
        bot.answer_callback_query(call.id, "La alarma no estaba activa o ya fue desactivada.")

def run_telegram():
    print("Bot de Telegram escuchando...")
    bot.infinity_polling()

# --- MAIN ---
if __name__ == "__main__":
    # Inicializar DB
    db_manager.init_db()
    
    # Crear Hilos
    thread_sensor = threading.Thread(target=sensor_loop, daemon=True)
    thread_flask = threading.Thread(target=run_flask, daemon=True)
    
    # Iniciar Hilos
    thread_sensor.start()
    thread_flask.start()
    
    # Telegram corre en el hilo principal (o también en hilo aparte si se prefiere)
    try:
        run_telegram()
    except KeyboardInterrupt:
        print("Apagando sistema...")
