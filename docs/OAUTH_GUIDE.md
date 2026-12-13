# OAuth Authorization Guide

This guide explains how to use OAuth authentication with BlizzardAPI v3 for user-specific endpoints.

## Table of Contents

- [Overview](#overview)
- [Client Credentials vs Authorization Code Flow](#client-credentials-vs-authorization-code-flow)
- [Quick Start](#quick-start)
- [Step-by-Step Guide](#step-by-step-guide)
- [Using Access Tokens](#using-access-tokens)
- [OAuth Scopes](#oauth-scopes)
- [Troubleshooting](#troubleshooting)

## Overview

Blizzard API uses two OAuth flows:

1. **Client Credentials** - Used for public game data (achievements, items, etc.)
2. **Authorization Code Flow** - Required for user-specific data (account profiles, private collections)

BlizzardAPI v3 handles client credentials automatically. For authorization code flow, you need to obtain a user access token manually.

## Client Credentials vs Authorization Code Flow

### Client Credentials (Automatic)

Used for public endpoints. BlizzardAPI handles this automatically:

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

# Automatically gets client credentials token
with BlizzardAPI(client_id, client_secret) as api:
    achievement = api.wow.game_data.get_achievement(
        region=Region.US,
        locale=Locale.EN_US,
        achievement_id=6
    )
```

**Endpoints using client credentials:**
- Game Data APIs (achievements, items, mounts, etc.)
- Public character profiles
- Guild information
- Most search endpoints

### Authorization Code Flow (Manual)

Required for user-specific endpoints. Requires user authorization:

```python
# Need to provide user access token
with BlizzardAPI(client_id, client_secret) as api:
    profile = api.wow.profile.get_account_profile_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=user_access_token  # Required!
    )
```

**Endpoints requiring authorization code flow:**
- Account profile summaries
- Account collections (private mounts, pets)
- Protected character profiles
- User-specific data

## Quick Start

### Step 1: Configure Redirect URI

The example script uses the standard Battle.net redirect, which needs no
local server: you copy the redirect URL from the browser's address bar.

- Redirect URI: `https://community.developer.battle.net/`

Configure it in your Battle.net application:
1. Go to https://develop.battle.net/access/clients
2. Select your application
3. Add the redirect URI
4. Save changes

### Step 2: Get a Token

```bash
python examples/oauth_example.py
```

The script:
1. Prints an authorization URL for you to visit
2. Asks you to paste the URL you were redirected to after authorizing
   (for example `https://community.developer.battle.net/?code=USxxxxx&state=...`)
3. Checks the `state` value and exchanges the code for an access token
4. Saves the token to `access_token.txt`

### Step 3: Use the Token

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

# Load the saved token
with open('access_token.txt') as f:
    access_token = f.read().strip()

# Use it with the API
with BlizzardAPI(client_id, client_secret) as api:
    profile = api.wow.profile.get_account_profile_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=access_token
    )

    print(f"Account ID: {profile['id']}")
    print(f"WoW Accounts: {len(profile['wow_accounts'])}")
```

## Step-by-Step Guide

### 1. Configure Your Application

Before starting, ensure your Battle.net application is configured:

1. **Create an Application** (if you haven't):
   - Go to https://develop.battle.net/access/clients
   - Click "Create Client"
   - Choose "Web Application"
   - Fill in the details

2. **Add Redirect URI**:
   - In your application settings
   - Add: `https://community.developer.battle.net/`
   - Save changes

3. **Note Your Credentials**:
   - Client ID
   - Client Secret
   - Keep these secure!

### 2. Understanding the OAuth Flow

The authorization code flow has 4 steps:

```
1. Your App                 →  Authorization URL  →  Battle.net
   (Redirect user)

2. Battle.net              →  User Login/Approve  →  User
   (User authorizes)

3. Battle.net              →  Redirect + Code     →  Your App
   (Authorization code)

4. Your App                →  Exchange Code       →  Battle.net
   (Gets access token)
```

### 3. Using the Example Script

`examples/oauth_example.py` runs this flow from a terminal:

```bash
python examples/oauth_example.py
```

**What happens:**

1. **Authorize**: Open the printed URL, log in, and approve the application
2. **Redirect**: Battle.net redirects to the configured redirect URI
3. **Paste**: Copy the redirect URL from the address bar into the script
4. **Token Exchange**: The script exchanges the code for a token
5. **Save**: The token is saved to `access_token.txt`

### 4. OAuth in Your Own Application

blizzardapi3 has the flow built in. You supply the redirect handling; the
library builds the URL, checks the callback, and exchanges the code:

```python
from blizzardapi3 import BlizzardAPI, parse_callback

REDIRECT_URI = "https://yourdomain.com/oauth/callback"

with BlizzardAPI(client_id, client_secret) as api:
    # Step 1: send the player to request.url and remember request.state
    # (in their session, for example)
    request = api.authorization_url(REDIRECT_URI, scopes=["wow.profile"])

    # Step 2: Battle.net redirects the player back to REDIRECT_URI with
    # ?code=...&state=... Pass the full callback URL (or its query string).
    # A state that does not match, or a declined authorization, raises
    # AuthenticationError.
    code = parse_callback(callback_url, expected_state=request.state)

    # Step 3: exchange the code for a token
    token = api.exchange_code(code, REDIRECT_URI)

    summary = api.wow.profile.get_account_profile_summary(access_token=token.access_token)
```

`exchange_code` returns a `UserToken` with `access_token`, `scopes`,
`expires_in`, `expires_at`, `is_expired`, and the full response as `raw`. Its
`repr` leaves the token out, so it is safe to log. `exchange_code_async` is the
async twin. The library does not store user tokens: where they live is up to
your application.

Errors:

- `TokenError`: the code is wrong, expired, already used, or was issued for a
  different redirect URI.
- `InvalidCredentialsError`: the client ID or secret was rejected.
- `TokenExpiredError`: raised later, by an endpoint call, when the user token
  has expired or been revoked. Send the player through the flow again.

## Using Access Tokens

### Passing Tokens to Endpoints

All profile endpoints that require OAuth accept an `access_token` parameter:

```python
from blizzardapi3 import BlizzardAPI, Region, Locale

with BlizzardAPI(client_id, client_secret) as api:
    # Account profile summary
    profile = api.wow.profile.get_account_profile_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=access_token
    )

    # Account mounts
    mounts = api.wow.profile.get_account_mounts_collection_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=access_token
    )

    # Account pets
    pets = api.wow.profile.get_account_pets_collection_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=access_token
    )
```

### Token Expiration

Access tokens expire after a certain time (usually 24 hours):

```python
import time
from pathlib import Path

def get_fresh_token():
    """Check if token is fresh, otherwise prompt for new one."""
    token_file = Path('access_token.txt')

    if not token_file.exists():
        print("No token found. Run: python examples/oauth_example.py")
        return None

    # Check file modification time
    token_age = time.time() - token_file.stat().st_mtime

    if token_age > 86400:  # 24 hours
        print("Token may be expired. Consider getting a new one.")

    with open(token_file) as f:
        return f.read().strip()
```

### Refreshing Tokens

If you want to implement token refresh (advanced):

```python
# When you get the initial token, save the refresh_token
token_response = {
    'access_token': 'USxxx...',
    'refresh_token': 'USyyy...',
    'expires_in': 86400
}

# Later, when token expires:
refresh_response = requests.post(
    'https://us.battle.net/oauth/token',
    auth=(client_id, client_secret),
    data={
        'grant_type': 'refresh_token',
        'refresh_token': refresh_token
    }
)

new_token_data = refresh_response.json()
```

## OAuth Scopes

Different endpoints require different scopes:

| Scope | Description | Endpoints |
|-------|-------------|-----------|
| `wow.profile` | World of Warcraft profile access | Account profile, collections |
| `sc2.profile` | StarCraft 2 profile access | SC2 account data |
| `d3.profile` | Diablo 3 profile access | D3 account data |
| `openid` | Basic user identification | User ID |

### Requesting Multiple Scopes

```python
auth_params = {
    'client_id': client_id,
    'redirect_uri': redirect_uri,
    'response_type': 'code',
    'scope': 'wow.profile sc2.profile',  # Space-separated
}
```

### Scope Requirements by Endpoint

**WoW Profile Endpoints (require `wow.profile`):**
- `get_account_profile_summary()`
- `get_account_collections_index()`
- `get_account_mounts_collection_summary()`
- `get_account_pets_collection_summary()`
- `get_account_heirlooms_collection_summary()`
- `get_account_toys_collection_summary()`
- `get_account_transmog_collection_summary()`
- `get_protected_character_profile_summary()`

**Public Endpoints (no scope required):**
- All game data endpoints
- Public character profiles
- Guild information

## Troubleshooting

### Issue: Redirect URI Mismatch

**Error**: `redirect_uri_mismatch`

**Solution**:
1. Check your Battle.net application settings
2. Ensure the redirect URI matches the registered one exactly, including the trailing slash: `https://community.developer.battle.net/`
3. No trailing slash
4. Correct port number
5. Save changes and wait a few minutes

### Issue: Invalid Scope

**Error**: `invalid_scope`

**Solution**:
- Verify scope name is correct: `wow.profile` (not `wow_profile`)
- Ensure your application has permission for that scope
- Some scopes may be restricted

### Issue: Token Expired

**Error**: 401 Unauthorized

**Solution**:
```python
# Endpoint calls raise TokenExpiredError for an expired or revoked user token.
# Send the player through the authorization flow again:
request = api.authorization_url(REDIRECT_URI, scopes=["wow.profile"])
# ... redirect, then:
token = api.exchange_code(code, REDIRECT_URI)
access_token = token.access_token
```

### Issue: No Authorization Code Received

**Checklist**:
1. ✓ Redirect URI configured in Battle.net app
2. ✓ Port not blocked by firewall
3. ✓ Browser opened the authorization URL
4. ✓ You clicked "Authorize" on Battle.net
5. ✓ Redirected back to the redirect URI
6. ✓ Local server was running

### Issue: HTTPS Required

Some environments require HTTPS. For production:

1. Use a proper domain with HTTPS
2. Deploy a web server to handle OAuth callback
3. Store tokens securely (not in plain text files)

**Production Example**:
```python
redirect_uri = "https://yourdomain.com/oauth/callback"
```

## Best Practices

### 1. Secure Token Storage

Don't commit tokens to version control:

```bash
# Add to .gitignore
access_token.txt
.env
```

### 2. Token Validation

Check if token is still valid:

```python
def validate_token(access_token, region="us"):
    """Check if token is valid."""
    url = "https://oauth.battle.net/oauth/check_token"

    response = requests.post(
        url,
        data={'token': access_token}
    )

    return response.status_code == 200
```

### 3. Error Handling

Handle token errors gracefully:

```python
from blizzardapi3.exceptions import ForbiddenError

try:
    profile = api.wow.profile.get_account_profile_summary(
        region=Region.US,
        locale=Locale.EN_US,
        access_token=access_token
    )
except ForbiddenError:
    print("Token expired or invalid. Please re-authorize.")
    # Trigger new OAuth flow
```

### 4. User Privacy

Be transparent about data access:
- Clearly state what data you're accessing
- Only request scopes you actually need
- Provide way for users to revoke access

## Testing OAuth Flow

```bash
# 1. Get token
python examples/oauth_example.py

# 2. Test endpoint
python examples/account_profile_example.py
```

Expected output:
```
Testing Account Profile Summary Endpoint
======================================================================

Fetching account profile summary...

✓ SUCCESS! Retrieved account profile
======================================================================
Account ID: 12345678

WoW Accounts: 1

  Account 1:
    ID: 87654321
    Characters: 15
      - Beyloc (Level 80 Warlock on Illidan)
      - ... and 14 more

======================================================================
Account Profile API is working correctly!
======================================================================
```

## Additional Resources

- [Blizzard OAuth Documentation](https://develop.battle.net/documentation/guides/using-oauth)
- [Battle.net Developer Portal](https://develop.battle.net)
- [OAuth 2.0 Specification](https://oauth.net/2/)

## Summary

1. **Configure** your Battle.net application with redirect URI
2. **Run** `examples/oauth_example.py` to get a user access token, or use `authorization_url` / `parse_callback` / `exchange_code` in your own application
3. **Use** the token with OAuth-required endpoints
4. **Handle** token expiration and errors gracefully

The example script is enough for trying things out. For production applications, add your own token storage and error handling.
