"""Explicit maintained CA bundle; certificate and hostname checks remain enabled."""
import ssl

def context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()
