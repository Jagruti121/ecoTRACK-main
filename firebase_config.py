"""
Firebase Configuration for EcoTrack
====================================
SETUP INSTRUCTIONS:
1. Go to https://console.firebase.google.com/
2. Create a new project (or use existing one)
3. Enable Authentication > Google Sign-In Method
4. Enable Cloud Firestore database
5. Go to Project Settings > Service Accounts
6. Click "Generate new private key" and download the JSON file
7. Save that JSON file as 'serviceAccountKey.json' in this project folder
8. Copy your Firebase web config from Project Settings > General > Your apps > Web app
9. Fill in the FIREBASE_WEB_CONFIG below
"""

import firebase_admin
from firebase_admin import credentials, firestore, auth
import os
import sys

# --- Path to your Firebase Admin SDK service account key ---
SERVICE_ACCOUNT_KEY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'serviceAccountKey.json')

# --- Firebase Web Config (for frontend Google Sign-In) ---
# Get this from Firebase Console > Project Settings > General > Your apps > Web app
FIREBASE_WEB_CONFIG = {
  "apiKey": "AIzaSyDILKSw9uN0v0-WFzTx8UXsUkPe8G-K2WU",
  "authDomain": "eco-track-64f53.firebaseapp.com",
  "databaseURL": "https://eco-track-64f53-default-rtdb.firebaseio.com",
  "projectId": "eco-track-64f53",
  "storageBucket": "eco-track-64f53.firebasestorage.app",
  "messagingSenderId": "167492706890",
  "appId": "1:167492706890:web:8ced5a20c2dc32151e7cb3",
  "measurementId": "G-4013JHLJNY"
}

def init_firebase():
    """Initialize Firebase Admin SDK"""
    if not os.path.exists(SERVICE_ACCOUNT_KEY_PATH):
        print("\n" + "=" * 60)
        print("  ⚠️  Firebase Service Account Key NOT FOUND!")
        print("=" * 60)
        print(f"  Expected at: {SERVICE_ACCOUNT_KEY_PATH}")
        print()
        print("  To fix this:")
        print("  1. Go to https://console.firebase.google.com/")
        print("  2. Open your project → Project Settings")
        print("  3. Go to 'Service accounts' tab")
        print("  4. Click 'Generate new private key'")
        print("  5. Save the downloaded JSON file as:")
        print(f"     serviceAccountKey.json")
        print("     in the ecotrack project folder")
        print("=" * 60 + "\n")
        sys.exit(1)

    if not firebase_admin._apps:
        cred = credentials.Certificate(SERVICE_ACCOUNT_KEY_PATH)
        firebase_admin.initialize_app(cred)
    return firestore.client()

# Initialize on import
db = init_firebase()
