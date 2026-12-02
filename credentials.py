"""App-scoped macOS Keychain storage; secrets never pass through shell arguments."""

from contextlib import contextmanager
import ctypes
import hashlib
import json
from pathlib import Path
import sys


class CredentialStoreError(ValueError):
    pass


class KeychainStore:
    def __init__(self, directory, origin, scope=None):
        if scope is None:
            scope = hashlib.sha256((str(Path(directory).resolve()) + "\n" + origin).encode()).hexdigest()[:24]
        if not isinstance(scope, str) or len(scope) != 24 or any(c not in "0123456789abcdef" for c in scope):
            raise CredentialStoreError("The saved Keychain identifier is invalid. Restore a valid local database.")
        self.scope = scope
        self.service = "PHAWM Community Workbench / " + scope
        self.account = "Wikibase bot credential"
        self.available = sys.platform == "darwin"
        if not self.available:
            return
        try:
            self.security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            pointer = ctypes.c_void_p
            self.cf.CFDictionaryCreateMutable.argtypes = [pointer, ctypes.c_long, pointer, pointer]
            self.cf.CFDictionaryCreateMutable.restype = pointer
            self.cf.CFDictionarySetValue.argtypes = [pointer, pointer, pointer]
            self.cf.CFStringCreateWithCString.argtypes = [pointer, ctypes.c_char_p, ctypes.c_uint32]
            self.cf.CFStringCreateWithCString.restype = pointer
            self.cf.CFDataCreate.argtypes = [pointer, pointer, ctypes.c_long]
            self.cf.CFDataCreate.restype = pointer
            self.cf.CFDataGetLength.argtypes = [pointer]
            self.cf.CFDataGetLength.restype = ctypes.c_long
            self.cf.CFDataGetBytePtr.argtypes = [pointer]
            self.cf.CFDataGetBytePtr.restype = pointer
            self.cf.CFRelease.argtypes = [pointer]
            for name, args in {"SecItemCopyMatching": [pointer, ctypes.POINTER(pointer)],
                               "SecItemAdd": [pointer, ctypes.POINTER(pointer)],
                               "SecItemUpdate": [pointer, pointer], "SecItemDelete": [pointer]}.items():
                function = getattr(self.security, name)
                function.argtypes, function.restype = args, ctypes.c_int32
        except (OSError, AttributeError):
            self.available = False

    def constant(self, name):
        library = self.cf if name.startswith("kCF") else self.security
        return ctypes.c_void_p.in_dll(library, name)

    @contextmanager
    def dictionary(self, values):
        if not self.available:
            raise CredentialStoreError("Remembering this connection requires macOS Keychain. Session-only login is still available.")
        dictionary = self.cf.CFDictionaryCreateMutable(None, 0, None, None)
        owned = []
        try:
            for key, value in values.items():
                if isinstance(value, str):
                    value = self.cf.CFStringCreateWithCString(None, value.encode(), 0x08000100)
                    owned.append(value)
                elif isinstance(value, bytes):
                    value = self.cf.CFDataCreate(None, ctypes.c_char_p(value), len(value))
                    owned.append(value)
                self.cf.CFDictionarySetValue(dictionary, self.constant(key), value)
            yield dictionary
        finally:
            self.cf.CFRelease(dictionary)
            for value in owned:
                self.cf.CFRelease(value)

    def query(self):
        if not self.available:
            raise CredentialStoreError("macOS Keychain is unavailable. Use session-only login.")
        return {"kSecClass": self.constant("kSecClassGenericPassword"),
                "kSecAttrService": self.service, "kSecAttrAccount": self.account}

    def check(self, status):
        if status == 100001:
            raise CredentialStoreError("This server's launch environment blocks macOS Keychain access (Operation not permitted). No credential was written to project files.")
        if status:
            raise CredentialStoreError("macOS Keychain access failed. Unlock your login keychain or allow access, then try again. No credential was written to project files. (" + str(status) + ")")

    def save(self, username, password):
        raw = json.dumps({"username": username, "password": password}).encode()
        query = self.query()
        with self.dictionary(query) as lookup, self.dictionary({"kSecValueData": raw}) as changes:
            status = self.security.SecItemUpdate(lookup, changes)
        if status == -25300:  # errSecItemNotFound: create only this application's item.
            with self.dictionary({**query, "kSecValueData": raw,
                                  "kSecAttrLabel": "PHAWM Community Workbench — Wikibase login"}) as item:
                status = self.security.SecItemAdd(item, None)
        self.check(status)

    def load(self):
        result = ctypes.c_void_p()
        with self.dictionary({**self.query(), "kSecReturnData": self.constant("kCFBooleanTrue")}) as query:
            status = self.security.SecItemCopyMatching(query, ctypes.byref(result))
        if status == -25300:
            return None
        self.check(status)
        try:
            size = self.cf.CFDataGetLength(result)
            if not 0 < size <= 10000:
                raise CredentialStoreError("The saved Wikibase credential is invalid. Sign out and connect again.")
            saved = json.loads(ctypes.string_at(self.cf.CFDataGetBytePtr(result), size))
            if not isinstance(saved, dict) or set(saved) != {"username", "password"} or any(not isinstance(v, str) for v in saved.values()):
                raise ValueError()
            return saved
        except (ValueError, TypeError):
            raise CredentialStoreError("The saved Wikibase credential is invalid. Sign out and connect again.") from None
        finally:
            self.cf.CFRelease(result)

    def delete(self):
        with self.dictionary(self.query()) as query:
            status = self.security.SecItemDelete(query)
        if status != -25300:
            self.check(status)
