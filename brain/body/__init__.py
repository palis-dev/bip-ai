"""O corpo do robô: protocolo do módulo de servos (ESP8266/ESP32), emulador do firmware, coreografia e transportes."""

from .body import Body
from .choreographer import gestures_from_text, plan_reply, split_stage_directions
from .controller import ServoController
from .drivers import BodyDriver, SerialBodyDriver, SimBodyDriver, TcpBodyDriver, build_body_driver
from .face import FaceLink, build_face
from .gas import GasLink, build_gas
from .poses import EMOTION_POSES, GESTURES, NEUTRAL, REACTIONS
from .protocol import JOINT_ORDER, JOINTS, make
from .touch import TouchLink, build_touch

__all__ = [
    "Body", "BodyDriver", "EMOTION_POSES", "FaceLink", "GESTURES", "GasLink", "JOINTS", "JOINT_ORDER", "NEUTRAL", "REACTIONS", "SerialBodyDriver", "ServoController",
    "SimBodyDriver", "TcpBodyDriver", "TouchLink", "build_body_driver", "build_face", "build_gas", "build_touch", "gestures_from_text", "make", "plan_reply", "split_stage_directions",
]
