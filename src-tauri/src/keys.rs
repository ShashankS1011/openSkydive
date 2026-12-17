//! Where an API key comes from: the environment, then the login shell, then the system keychain.
//! Keys are never written to a file of ours.

pub const SERVICE: &str = "dev.thinkflowlab.openskydive";

pub trait KeyVault: Send + Sync {
    fn get(&self, variable: &str) -> Option<String>;
    fn set(&self, variable: &str, key: &str) -> Result<(), String>;
}

/// The variable that holds each provider's key. Providers that run locally need none.
pub fn key_variable(provider: &str) -> Option<&'static str> {
    match provider {
        "openrouter" => Some("OPENROUTER_API_KEY"),
        "anthropic" => Some("ANTHROPIC_API_KEY"),
        "openai" => Some("OPENAI_API_KEY"),
        "google" => Some("GEMINI_API_KEY"),
        "custom" => Some("OPENSKYDIVE_API_KEY"),
        _ => None,
    }
}

const KNOWN: [&str; 5] = [
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "OPENSKYDIVE_API_KEY",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KeySource {
    /// This process's environment or the login shell's.
    Environment,
    Keychain,
}

/// The key and where it was found: the environment first, then the keychain.
pub fn locate_key(
    variable: &str,
    shell: &dyn Fn(&str) -> Option<String>,
    vault: &dyn KeyVault,
) -> Option<(String, KeySource)> {
    let from_shell = shell(variable).map(|key| (key, KeySource::Environment));
    from_shell
        .or_else(|| vault.get(variable).map(|key| (key, KeySource::Keychain)))
        .filter(|(key, _)| !key.is_empty())
}

pub fn find_key(variable: &str, shell: &dyn Fn(&str) -> Option<String>, vault: &dyn KeyVault) -> Option<String> {
    locate_key(variable, shell, vault).map(|(key, _)| key)
}

pub fn store_key(vault: &dyn KeyVault, variable: &str, key: &str) -> Result<(), String> {
    if !KNOWN.contains(&variable) {
        return Err(format!("{variable} is not a key openSkydive uses"));
    }
    let key = key.trim();
    if key.is_empty() {
        return Err("The key is empty".into());
    }
    vault.set(variable, key)
}

/// The system keychain: Keychain on macOS, Credential Manager on Windows, Secret Service on Linux.
pub struct SystemVault;

impl KeyVault for SystemVault {
    fn get(&self, variable: &str) -> Option<String> {
        keyring::Entry::new(SERVICE, variable).ok()?.get_password().ok()
    }

    fn set(&self, variable: &str, key: &str) -> Result<(), String> {
        let entry = keyring::Entry::new(SERVICE, variable).map_err(|e| e.to_string())?;
        entry.set_password(key).map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use keyring::credential::CredentialPersistence;
    use std::collections::HashMap;
    use std::sync::Mutex;

    #[test]
    fn the_default_keyring_backend_persists_keys() {
        // keyring falls back to an in-memory store on a platform it has no backend feature for.
        let persistence = keyring::default::default_credential_builder().persistence();
        assert!(matches!(persistence, CredentialPersistence::UntilDelete));
    }

    #[derive(Default)]
    struct MemoryVault(Mutex<HashMap<String, String>>);

    impl KeyVault for MemoryVault {
        fn get(&self, variable: &str) -> Option<String> {
            self.0.lock().unwrap().get(variable).cloned()
        }
        fn set(&self, variable: &str, key: &str) -> Result<(), String> {
            self.0.lock().unwrap().insert(variable.into(), key.into());
            Ok(())
        }
    }

    fn none(_: &str) -> Option<String> {
        None
    }

    #[test]
    fn the_shell_wins_over_the_keychain() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        let shell = |_: &str| Some("from-shell".to_string());
        assert_eq!(
            find_key("OPENROUTER_API_KEY", &shell, &vault),
            Some("from-shell".into())
        );
    }

    #[test]
    fn the_keychain_is_used_when_the_shell_has_nothing() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        assert_eq!(
            find_key("OPENROUTER_API_KEY", &none, &vault),
            Some("from-keychain".into())
        );
    }

    #[test]
    fn where_the_key_was_found_is_named() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "from-keychain").unwrap();
        let shell = |_: &str| Some("from-shell".to_string());
        assert_eq!(
            locate_key("OPENROUTER_API_KEY", &shell, &vault),
            Some(("from-shell".into(), KeySource::Environment))
        );
        assert_eq!(
            locate_key("OPENROUTER_API_KEY", &none, &vault),
            Some(("from-keychain".into(), KeySource::Keychain))
        );
    }

    #[test]
    fn nothing_anywhere_is_none() {
        assert_eq!(find_key("OPENROUTER_API_KEY", &none, &MemoryVault::default()), None);
    }

    #[test]
    fn an_empty_stored_key_counts_as_none() {
        let vault = MemoryVault::default();
        vault.set("OPENROUTER_API_KEY", "").unwrap();
        assert_eq!(find_key("OPENROUTER_API_KEY", &none, &vault), None);
    }

    #[test]
    fn the_demo_provider_needs_no_key() {
        assert_eq!(key_variable("demo"), None);
    }

    #[test]
    fn only_known_variables_can_be_stored() {
        assert!(store_key(&MemoryVault::default(), "PATH", "x").is_err());
        assert!(store_key(&MemoryVault::default(), "OPENROUTER_API_KEY", "sk").is_ok());
    }

    #[test]
    fn an_empty_key_is_refused() {
        assert!(store_key(&MemoryVault::default(), "OPENROUTER_API_KEY", "  ").is_err());
    }
}
