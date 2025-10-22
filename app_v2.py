from flask import Flask, request, jsonify, render_template
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import paho.mqtt.client as mqtt
import threading
import json

app = Flask(__name__)

# Database configuration
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///smart_home2.db'  # Database URI
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = 'your-secret-key-here'

db = SQLAlchemy(app)

# MQTT Configuration
MQTT_BROKER = "10.168.10.133"  # atau IP broker MQTT Anda
MQTT_PORT = 1883
MQTT_TOPIC_COMMAND = "smarthome/ac/command"
MQTT_TOPIC_ACK = "smarthome/ac/ack"

class Command(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    power = db.Column(db.String(3), nullable=True)
    mode = db.Column(db.String(50), nullable=True)
    temp = db.Column(db.Integer, nullable=True)
    fan_speed = db.Column(db.String(50), nullable=True)
    jet_mode = db.Column(db.String(3), nullable=True)

    # Tambahkan field untuk toggle
    command_type = db.Column(db.String(20), default='state')  # 'state' atau 'toggle'
    toggle_name = db.Column(db.String(50), nullable=True)  # 'swing'

    hex_code = db.Column(db.String(20), nullable=False)
    power_on_code = db.Column(db.String(20), nullable=True)

mqtt_client = None

def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print("Connected to MQTT Broker!")
        client.subscribe(MQTT_TOPIC_ACK)
    else:
        print(f"Failed to connect, return code {rc}")

def init_mqtt():
    """Initialize MQTT client"""
    global mqtt_client

    mqtt_client = mqtt.Client()
    mqtt_client.on_connect = on_connect
    mqtt_client.on_message = on_message

    try:
        mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
        mqtt_client.loop_start()
        print("MQTT client started")
    except Exception as e:
        print(f"Failed to connect to MQTT broker: {e}")

def publish_command_to_mqtt(hex_code, command_type):
    """Publish command to MQTT and log to history"""
    # Create history record
    history = CommandHistory(
        hex_code=hex_code,
        command_type=command_type,
        status='sent',
        mqtt_published=False
    )
    db.session.add(history)
    db.session.commit()

    if mqtt_client:
        payload = {
            'queue_id': history.id,  # Tetap kirim ID untuk tracking
            'hex_code': hex_code,
            'command_type': command_type,
            'timestamp': datetime.now().isoformat()
        }

        result = mqtt_client.publish(
            MQTT_TOPIC_COMMAND,
            json.dumps(payload),
            qos=1
        )

        if result.rc == mqtt.MQTT_ERR_SUCCESS:
            history.mqtt_published = True
            db.session.commit()
            print(f"Published command {history.id} to MQTT")
            return True, history.id
        else:
            history.status = 'failed'
            history.error_message = 'MQTT publish failed'
            db.session.commit()
            return False, history.id

    history.status = 'failed'
    history.error_message = 'MQTT client not available'
    db.session.commit()
    return False, history.id

def on_message(client, userdata, msg):
    """Handle acknowledgment from microcontroller"""
    try:
        payload = json.loads(msg.payload.decode())

        if msg.topic == MQTT_TOPIC_ACK:
            queue_id = payload.get('queue_id')
            status = payload.get('status')

            if queue_id:
                with app.app_context():
                    history = CommandHistory.query.get(queue_id)
                    if history:
                        history.status = status
                        history.completed_at = datetime.utcnow()
                        db.session.commit()
                        print(f"Command {queue_id} marked as {status} via MQTT")
    except Exception as e:
        print(f"Error processing MQTT message: {e}")

class CommandHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    hex_code = db.Column(db.String(20), nullable=False)
    command_type = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(20), default='sent')  # sent/done/failed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)

    # Tambahan untuk audit
    mqtt_published = db.Column(db.Boolean, default=False)
    error_message = db.Column(db.String(200), nullable=True)

    def __repr__(self):
        return f'<CommandHistory {self.id}-{self.command_type}-{self.status}>'

class ACState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    power = db.Column(db.String(10), nullable=False, default='OFF')
    mode = db.Column(db.String(20), nullable=True)
    temp = db.Column(db.Integer, nullable=True, default=24)
    fan_speed = db.Column(db.String(20), nullable=True, default='Medium')
    jet_mode = db.Column(db.String(10), nullable=True, default='OFF')
    swing = db.Column(db.String(10), nullable=False, default='OFF')
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Menyimpan state Cooling terakhir
    last_cooling_temp = db.Column(db.Integer, nullable=True, default=24)
    last_cooling_fan = db.Column(db.String(20), nullable=True, default='Medium')

    def to_dict(self):
        return {
            'power': self.power,
            'mode': self.mode,
            'temp': self.temp,
            'fan_speed': self.fan_speed,
            'jet_mode': self.jet_mode,
            'swing': self.swing,
            'last_cooling_temp': self.last_cooling_temp,
            'last_cooling_fan': self.last_cooling_fan,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }

    def __repr__(self):
        return f'<ACState {self.power}-{self.mode}-{self.temp}-{self.fan_speed}>'

def get_current_ac_state():
    """Get current AC state from database"""
    state = ACState.query.first()
    if not state:
        # Create default state if none exists
        state = ACState(
            power='OFF',
            mode=None,
            temp=24,
            fan_speed='Medium',
            jet_mode='OFF',
            swing='OFF'
        )
        db.session.add(state)
        db.session.commit()
    return state

def update_ac_state(**kwargs):
    """Update AC state in database"""
    from datetime import datetime, timezone

    state = get_current_ac_state()

    # Simpan state Cooling sebelum diubah (jika sedang di mode Cooling)
    if state.mode == 'Cooling' and state.temp and state.fan_speed:
        # Jangan update last_cooling kalau yang diubah adalah power OFF
        if not (kwargs.get('power') == 'OFF'):
            state.last_cooling_temp = state.temp
            state.last_cooling_fan = state.fan_speed

    for key, value in kwargs.items():
        if hasattr(state, key):
            setattr(state, key, value)

    state.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    return state

# Initialize database and populate with sample data
def init_db():
    with app.app_context():
        db.drop_all()
        db.create_all()

        # Initialize AC state
        if ACState.query.first() is None:
            initial_state = ACState(
                power='OFF',
                mode=None,
                temp=24,
                fan_speed='Medium',
                jet_mode='OFF',
                swing='OFF',
                last_cooling_temp=24,
                last_cooling_fan='Medium'
            )
            db.session.add(initial_state)

        # Check if data already exists
        if Command.query.first() is None:
            # Sample AC commands data
            commands_data = [
                # Power OFF
                {'power': 'OFF', 'mode': None, 'temp': None, 'fan_speed': None, 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '88C0051', 'power_on_code': None},

                # Cooling 18°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 18, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880830B', 'power_on_code': '8800303'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 18, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880832D', 'power_on_code': '8800325'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 18, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880834F', 'power_on_code': '8800347'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 18, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808350', 'power_on_code': '8800358'},

                # Cooling 19°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 19, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880840C', 'power_on_code': '8800404'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 19, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880842E', 'power_on_code': '8800426'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 19, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808440', 'power_on_code': '8800448'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 19, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808451', 'power_on_code': '8800459'},

                # Cooling 20°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 20, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880850D', 'power_on_code': '8800505'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 20, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880852F', 'power_on_code': '8800527'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 20, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808541', 'power_on_code': '8800549'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 20, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808552', 'power_on_code': '880055A'},

                # Cooling 21°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 21, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880860E', 'power_on_code': '8800606'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 21, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808620', 'power_on_code': '8800628'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 21, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808642', 'power_on_code': '880064A'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 21, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808653', 'power_on_code': '880065B'},

                # Cooling 22°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 22, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '880870F', 'power_on_code': '8800707'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 22, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808721', 'power_on_code': '8800729'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 22, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808743', 'power_on_code': '880074B'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 22, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808754', 'power_on_code': '880075C'},

                # Cooling 23°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 23, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808800', 'power_on_code': '8800808'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 23, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808822', 'power_on_code': '880082A'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 23, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808844', 'power_on_code': '880084C'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 23, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808855', 'power_on_code': '880085D'},

                # Cooling 24°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 24, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808901', 'power_on_code': '8800909'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 24, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808923', 'power_on_code': '880092B'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 24, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808945', 'power_on_code': '880094D'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 24, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808956', 'power_on_code': '880095E'},

                # Cooling 25°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 25, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808A02', 'power_on_code': '8800A0A'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 25, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808A24', 'power_on_code': '8800A2C'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 25, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808A46', 'power_on_code': '8800A4E'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 25, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808A57', 'power_on_code': '8800A5F'},

                # Cooling 26°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 26, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808B03', 'power_on_code': '8800B0B'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 26, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808B25', 'power_on_code': '8800B2D'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 26, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808B47', 'power_on_code': '8800B4F'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 26, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808B58', 'power_on_code': '8800B50'},

                # Cooling 27°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 27, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808C04', 'power_on_code': '8800C0C'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 27, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808C26', 'power_on_code': '8800C2E'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 27, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808C48', 'power_on_code': '8800C40'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 27, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808C59', 'power_on_code': '8800C51'},

                # Cooling 28°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 28, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808D05', 'power_on_code': '8800D0D'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 28, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808D27', 'power_on_code': '8800D2F'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 28, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808D49', 'power_on_code': '8800D41'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 28, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808D5A', 'power_on_code': '8800D52'},

                # Cooling 29°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 29, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808E06', 'power_on_code': '8800E0E'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 29, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808E28', 'power_on_code': '8800E20'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 29, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808E4A', 'power_on_code': '8800E42'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 29, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808E5B', 'power_on_code': '8800E53'},

                # Cooling 30°C
                {'power': 'ON', 'mode': 'Cooling', 'temp': 30, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808F07', 'power_on_code': '8800F0F'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 30, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808F29', 'power_on_code': '8800F21'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 30, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808F4B', 'power_on_code': '8800F43'},
                {'power': 'ON', 'mode': 'Cooling', 'temp': 30, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8808F5C', 'power_on_code': '8800F54'},

                # Dry Mode
                {'power': 'ON', 'mode': 'Dry', 'temp': None, 'fan_speed': 'Low', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8809801', 'power_on_code': None},
                {'power': 'ON', 'mode': 'Dry', 'temp': None, 'fan_speed': 'Medium', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8809823', 'power_on_code': None},
                {'power': 'ON', 'mode': 'Dry', 'temp': None, 'fan_speed': 'High', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8809845', 'power_on_code': None},
                {'power': 'ON', 'mode': 'Dry', 'temp': None, 'fan_speed': 'Turbo', 'jet_mode': 'OFF',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8809856', 'power_on_code': None},

                # Jet Mode
                {'power': 'ON', 'mode': 'Jet Mode', 'temp': None, 'fan_speed': 'Max', 'jet_mode': 'ON',
                 'command_type': 'state', 'toggle_name': None,
                 'hex_code': '8810089', 'power_on_code': None},

                # Swing Toggle
                {'power': None, 'mode': None, 'temp': None, 'fan_speed': None, 'jet_mode': None,
                 'command_type': 'toggle', 'toggle_name': 'swing',
                 'hex_code': '8810001', 'power_on_code': None},
            ]

            for cmd_data in commands_data:
                command = Command(**cmd_data)
                db.session.add(command)

            db.session.commit()
            print("Database initialized with sample data!")

# Add this route to your app.py file

def update_ac_state(**kwargs):
    """Update AC state in database"""
    state = get_current_ac_state()

    for key, value in kwargs.items():
        if hasattr(state, key):
            setattr(state, key, value)

    # Fix deprecation warning
    from datetime import datetime, timezone
    state.updated_at = datetime.now(timezone.utc)
    db.session.commit()
    return state

@app.route('/control', methods=['POST'])
def control_ac():
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        command_type = data.get('type')
        value = data.get('value')

        if not command_type:
            return jsonify({'error': 'Command type required'}), 400

        # Get current state from database
        current_state = get_current_ac_state()
        was_ac_off = current_state.power == 'OFF'

        # Handle different command types and update state
        if command_type == 'power':
            if value == 'OFF':
                # Simpan cooling state terakhir sebelum OFF
                if current_state.mode == 'Cooling':
                    update_ac_state(
                        last_cooling_temp=current_state.temp,
                        last_cooling_fan=current_state.fan_speed
                    )

                # Update state to OFF
                update_ac_state(power='OFF', mode=None, jet_mode='OFF', swing='OFF')

                # Find power off command
                command = Command.query.filter_by(
                    power='OFF',
                    mode=None,
                    temp=None,
                    fan_speed=None,
                    jet_mode='OFF',
                    command_type='state'
                ).first()

                if command:
                    publish_success, history_id = publish_command_to_mqtt(command.hex_code, 'power_off')

                    if publish_success:
                        return jsonify({
                            'success': True,
                            'message': 'AC turned OFF',
                            'history_id': history_id,
                            'state': get_current_ac_state().to_dict()
                        })
                    else:
                        return jsonify({'error': 'Failed to publish MQTT command'}), 500
                else:
                    return jsonify({'error': 'Power OFF command not found in database'}), 404
            else:
                # Power ON - gunakan nilai Cooling terakhir
                restore_temp = current_state.last_cooling_temp or 24
                restore_fan = current_state.last_cooling_fan or 'Medium'

                update_ac_state(
                    power='ON',
                    mode='Cooling',
                    temp=restore_temp,
                    fan_speed=restore_fan,
                    jet_mode='OFF'
                )

        elif command_type == 'mode':
            if value == 'Jet Mode':
                update_ac_state(mode=value, power='ON', jet_mode='ON', fan_speed='Max', temp=None)
            elif value == 'Dry':
                update_ac_state(mode=value, power='ON', jet_mode='OFF', temp=None, fan_speed='Medium')
            else:  # Cooling - gunakan nilai terakhir
                restore_temp = current_state.last_cooling_temp if current_state.mode != 'Cooling' else current_state.temp
                restore_fan = current_state.last_cooling_fan if current_state.mode != 'Cooling' else current_state.fan_speed

                update_ac_state(
                    mode='Cooling',
                    power='ON',
                    jet_mode='OFF',
                    temp=restore_temp or 24,
                    fan_speed=restore_fan or 'Medium'
                )

        elif command_type == 'temp':
            if current_state.mode == 'Cooling':
                update_ac_state(temp=int(value))
            else:
                return jsonify({'error': 'Temperature can only be controlled in Cooling mode'}), 400

        elif command_type == 'fan_speed':
            if current_state.mode != 'Jet Mode':
                update_ac_state(fan_speed=value)
            else:
                return jsonify({'error': 'Fan speed cannot be controlled in Jet Mode'}), 400

        elif command_type == 'swing':
            # Toggle swing state
            new_swing = 'ON' if current_state.swing == 'OFF' else 'OFF'
            update_ac_state(swing=new_swing)

            # Query swing toggle command
            toggle = Command.query.filter_by(
                command_type='toggle',
                toggle_name='swing'
            ).first()

            if toggle:
                # Publish to MQTT
                publish_success, history_id = publish_command_to_mqtt(toggle.hex_code, 'toggle')

                if publish_success:
                    return jsonify({
                        'success': True,
                        'message': f'Swing toggled to {new_swing}',
                        'history_id': history_id,
                        'state': get_current_ac_state().to_dict()
                    })
                else:
                    return jsonify({'error': 'Failed to publish MQTT command'}), 500
            else:
                return jsonify({'error': 'Swing toggle not found'}), 404

        else:
            return jsonify({'error': 'Invalid command type'}), 400

        # Find and send the command (except for swing and power OFF)
        if command_type not in ['swing'] and not (command_type == 'power' and value == 'OFF'):
            # Get updated state after changes
            updated_state = get_current_ac_state()

            # Build query parameters based on current state
            query_params = {
                'power': updated_state.power,
                'mode': updated_state.mode,
                'jet_mode': updated_state.jet_mode,
                'fan_speed': updated_state.fan_speed,
                'command_type': 'state'  # Tambahkan ini!
            }

            # Add temp only for Cooling mode
            if updated_state.mode == 'Cooling':
                query_params['temp'] = updated_state.temp
            else:
                query_params['temp'] = None

            print(f"Looking for command with params: {query_params}")
            command = Command.query.filter_by(**query_params).first()

            if command:
                # Determine which hex code to use based on initial power state
                hex_code_to_use = command.power_on_code if was_ac_off and command.power_on_code else command.hex_code

                print(f"Sending command: hex={hex_code_to_use}, was_ac_off={was_ac_off}")

                # Publish to MQTT immediately
                publish_success, history_id = publish_command_to_mqtt(hex_code_to_use, 'command')

                if publish_success:
                    return jsonify({
                        'success': True,
                        'message': 'Command sent successfully',
                        'history_id': history_id,
                        'state': updated_state.to_dict()
                    })
                else:
                    return jsonify({'error': 'Failed to publish MQTT command'}), 500
            else:
                return jsonify({
                    'error': 'Command not found',
                    'params': query_params,
                    'message': 'No matching command in database'
                }), 404

        # Should not reach here
        return jsonify({'error': 'Unexpected error'}), 500

    except Exception as e:
        print(f"Error in control_ac: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

@app.route('/status', methods=['GET'])
def get_status():
    current_state = get_current_ac_state()

    # Hitung statistik command
    total_sent = CommandHistory.query.filter_by(status='sent').count()
    total_done = CommandHistory.query.filter_by(status='done').count()
    total_failed = CommandHistory.query.filter_by(status='failed').count()

    return jsonify({
        'current_state': current_state.to_dict(),
        'command_stats': {
            'sent': total_sent,
            'done': total_done,
            'failed': total_failed
        }
    })

# Frontend Route
@app.route('/')
def index():
    return render_template('index2.html')

if __name__ == '__main__':
    init_db()
    init_mqtt()  # Initialize MQTT before running Flask
    app.run(debug=True, host='0.0.0.0', port=5000)