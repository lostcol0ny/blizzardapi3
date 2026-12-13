"""OAuth Example - Obtain a user access token for account profile endpoints.

This example walks through the OAuth authorization-code flow using the
helpers built into blizzardapi3.

Usage:
    1. Add https://community.developer.battle.net/ as a redirect URI for your
       client at https://develop.battle.net/access/clients
    2. Run: python oauth_example.py
    3. Visit the URL it prints and authorize
    4. Paste the full URL you were redirected to back into the script
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv

from blizzardapi3 import BlizzardAPI, BlizzardAPIError, parse_callback

REDIRECT_URI = "https://community.developer.battle.net/"


def main():
    """Run the OAuth flow."""
    load_dotenv()

    client_id = os.environ.get("BLIZZARD_CLIENT_ID")
    client_secret = os.environ.get("BLIZZARD_CLIENT_SECRET")

    if not client_id or not client_secret:
        print("Error: Set BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET")
        return

    print("=" * 70)
    print("OAuth Authorization Code Flow")
    print("=" * 70)

    with BlizzardAPI(client_id, client_secret) as api:
        # Step 1: Build the authorization URL. The state value ties the
        # redirect we get back to this request.
        request = api.authorization_url(REDIRECT_URI, scopes=["wow.profile"])

        print("\nStep 1: Visit this URL to authorize:")
        print(f"\n{request.url}\n")
        print("Step 2: After authorizing, copy the full URL you were redirected to")
        print(f"Example: {REDIRECT_URI}?code=USxxxxx&state=...")
        callback = input("\nPaste the redirect URL here: ").strip()

        try:
            # Step 3: Check the state and pull out the code, then trade it for a token.
            code = parse_callback(callback, expected_state=request.state)
            token = api.exchange_code(code, REDIRECT_URI)
        except BlizzardAPIError as e:
            print(f"\n[ERROR] {e}")
            return

    print("\n[OK] Access token obtained!")
    print(f"Scopes: {', '.join(token.scopes)}")
    print(f"Expires in: {token.expires_in} seconds")

    # Save the token. Keep these files out of version control.
    token_file = Path(__file__).parent.parent / "access_token.txt"
    token_file.write_text(token.access_token)

    token_json_file = Path(__file__).parent.parent / "access_token.json"
    token_json_file.write_text(json.dumps(token.raw, indent=2))

    print(f"\nToken saved to: {token_file}")
    print(f"Full response: {token_json_file}")
    print("\nYou can now run: python examples/account_profile_example.py")
    print("=" * 70)


if __name__ == "__main__":
    main()
