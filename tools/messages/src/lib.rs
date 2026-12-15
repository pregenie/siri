//! Narrow Olm adapter. Account and session snapshots are secrets and stay in the browser vault.
use serde_json::{from_str, json};
use vodozemac::{
    Curve25519PublicKey,
    olm::{Account, OlmMessage, Session, SessionConfig},
};
use wasm_bindgen::prelude::*;

fn invalid<E>(_: E) -> JsError {
    JsError::new("Could not authenticate this contact or message")
}

#[wasm_bindgen]
pub fn invite() -> Result<String, JsError> {
    let mut account = Account::new();
    account.generate_one_time_keys(1);
    let keys = account.one_time_keys();
    let key = keys.values().next().ok_or_else(|| invalid(()))?;
    Ok(json!({
        "account": account.pickle(),
        "identity": account.curve25519_key().to_base64(),
        "prekey": key.to_base64()
    })
    .to_string())
}

#[wasm_bindgen]
pub fn answer(identity: &str, prekey: &str, challenge: &str) -> Result<String, JsError> {
    let account = Account::new();
    let mut session = account
        .create_outbound_session(
            SessionConfig::version_1(),
            Curve25519PublicKey::from_base64(identity).map_err(invalid)?,
            Curve25519PublicKey::from_base64(prekey).map_err(invalid)?,
        )
        .map_err(invalid)?;
    let hello = session.encrypt(challenge).map_err(invalid)?;
    Ok(json!({
        "session": session.pickle(),
        "identity": account.curve25519_key().to_base64(),
        "hello": hello
    })
    .to_string())
}

#[wasm_bindgen]
pub fn finish(
    account: &str,
    identity: &str,
    hello: &str,
    challenge: &str,
) -> Result<String, JsError> {
    let mut account = Account::from_pickle(from_str(account).map_err(invalid)?);
    let OlmMessage::PreKey(message) = from_str(hello).map_err(invalid)? else {
        return Err(invalid(()));
    };
    let result = account
        .create_inbound_session(
            SessionConfig::version_1(),
            Curve25519PublicKey::from_base64(identity).map_err(invalid)?,
            &message,
        )
        .map_err(invalid)?;
    if result.plaintext != challenge.as_bytes() {
        return Err(invalid(()));
    }
    serde_json::to_string(&result.session.pickle()).map_err(invalid)
}

#[wasm_bindgen]
pub fn encrypt(state: &str, text: &str) -> Result<String, JsError> {
    let mut session = Session::from_pickle(from_str(state).map_err(invalid)?);
    let packet = session.encrypt(text).map_err(invalid)?;
    Ok(json!({"session": session.pickle(), "packet": packet}).to_string())
}

#[wasm_bindgen]
pub fn decrypt(state: &str, packet: &str) -> Result<String, JsError> {
    let mut session = Session::from_pickle(from_str(state).map_err(invalid)?);
    let plaintext = session
        .decrypt(&from_str(packet).map_err(invalid)?)
        .map_err(invalid)?;
    let text = String::from_utf8(plaintext).map_err(invalid)?;
    Ok(json!({"session": session.pickle(), "text": text}).to_string())
}
