"""Persistent SQLite storage package for SmartRoom IoT Gateway."""

from gateway.storage.db_manager import DatabaseManager, PRIMARY_ROOM_ID

__all__ = ["DatabaseManager", "PRIMARY_ROOM_ID"]
