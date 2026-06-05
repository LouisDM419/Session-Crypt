import base64
import hashlib
from typing import Tuple
from cryptography.fernet import Fernet
from app.core.config import settings

def derive_envelope_keys(master_key: str) -> Tuple[str, str]:
    """
    Derives two distinct, cryptographically secure 32-byte Fernet keys 
    deterministically from a single master key string.
    This ensures we only need to manage a single key in settings/env.
    """
    master_bytes = master_key.encode()
    # Use SHA-256 to hash the master key with distinct salt bytes for domain separation
    hash1 = hashlib.sha256(master_bytes + b"_primary_envelope").digest()
    hash2 = hashlib.sha256(master_bytes + b"_secondary_envelope").digest()
    
    # Base64 urlsafe-encode to make them valid Fernet keys
    key1 = base64.urlsafe_b64encode(hash1).decode()
    key2 = base64.urlsafe_b64encode(hash2).decode()
    return key1, key2

def dual_envelope_encrypt(plaintext_key: str) -> str:
    """
    Encrypts a session key (plaintext_key) using two layers of Fernet keys
    derived from the system master key.
    Provides hierarchical key protection (envelope encryption KEK layer).
    """
    key1, key2 = derive_envelope_keys(settings.SYSTEM_MASTER_KEY)
    f1 = Fernet(key1.encode())
    f2 = Fernet(key2.encode())
    
    # 1. Base64 encode the value (Step 1)
    step1 = base64.b64encode(plaintext_key.encode()).decode()
    # 2. Encrypt with key1 (Step 2)
    step2 = f1.encrypt(step1.encode()).decode()
    # 3. Encrypt with key2 (Step 3)
    step3 = f2.encrypt(step2.encode()).decode()
    
    return step3

def dual_envelope_decrypt(encrypted_key: str) -> str:
    """
    Decrypts an envelope-encrypted session key using the derived master keys.
    Returns the raw session-specific key.
    """
    try:
        key1, key2 = derive_envelope_keys(settings.SYSTEM_MASTER_KEY)
        f1 = Fernet(key1.encode())
        f2 = Fernet(key2.encode())
        
        # Reverse the encryption steps
        step2 = f2.decrypt(encrypted_key.encode()).decode()
        step1 = f1.decrypt(step2.encode()).decode()
        plaintext_key = base64.b64decode(step1.encode()).decode()
        return plaintext_key
    except Exception as e:
        raise ValueError("Failed to decrypt the session key using master keys.") from e

def generate_session_key() -> str:
    """
    Generates a unique, cryptographically secure key for a ChatSession (Data Encryption Key).
    """
    return Fernet.generate_key().decode()

def encrypt_message(text: str, session_key: str) -> str:
    """
    Encrypts a message using a session-specific Fernet key.
    """
    f = Fernet(session_key.encode())
    return f.encrypt(text.encode()).decode()

def decrypt_message(ciphertext: str, session_key: str) -> str:
    """
    Decrypts a message using a session-specific Fernet key.
    """
    f = Fernet(session_key.encode())
    return f.decrypt(ciphertext.encode()).decode()



