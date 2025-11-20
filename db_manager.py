import sqlite3
import time
from config import DB_NAME

def get_db_connection():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Inicializa la base de datos con las tablas necesarias."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Tabla de Usuarios Autorizados
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER UNIQUE NOT NULL,
            username TEXT,
            role TEXT DEFAULT 'user', -- 'admin' o 'user'
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Tabla de Historial de Eventos
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL, -- 'ALARM_TRIGGERED', 'ALARM_STOPPED', 'SYSTEM_START'
            details TEXT,
            user_id INTEGER, -- Quién realizó la acción (si aplica)
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    conn.commit()
    conn.close()
    print("Base de datos inicializada.")

def add_user(telegram_id, username, role='user'):
    """Agrega un nuevo usuario autorizado."""
    try:
        conn = get_db_connection()
        conn.execute('INSERT INTO users (telegram_id, username, role) VALUES (?, ?, ?)', 
                     (telegram_id, username, role))
        conn.commit()
        conn.close()
        return True
    except sqlite3.IntegrityError:
        return False # El usuario ya existe

def remove_user(telegram_id):
    """Elimina un usuario."""
    conn = get_db_connection()
    conn.execute('DELETE FROM users WHERE telegram_id = ?', (telegram_id,))
    conn.commit()
    conn.close()

def get_all_users():
    """Obtiene todos los usuarios para enviar alertas masivas."""
    conn = get_db_connection()
    users = conn.execute('SELECT telegram_id FROM users').fetchall()
    conn.close()
    return [u['telegram_id'] for u in users]

def is_admin(telegram_id):
    """Verifica si un usuario es administrador."""
    conn = get_db_connection()
    user = conn.execute('SELECT role FROM users WHERE telegram_id = ?', (telegram_id,)).fetchone()
    conn.close()
    return user and user['role'] == 'admin'

def log_event(event_type, details="", user_id=None):
    """Registra un evento en el historial."""
    conn = get_db_connection()
    conn.execute('INSERT INTO history (event_type, details, user_id) VALUES (?, ?, ?)',
                 (event_type, details, user_id))
    conn.commit()
    conn.close()

# Inicializar DB al importar si no existe
if __name__ == "__main__":
    init_db()
