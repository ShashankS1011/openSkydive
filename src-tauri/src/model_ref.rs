//! The short form `provider/model`, for example `openrouter/anthropic/claude-haiku-5.5`.

use serde::{Deserialize, Serialize};
use thiserror::Error;

pub const PROVIDERS: [&str; 8] = [
    "openrouter",
    "anthropic",
    "openai",
    "google",
    "ollama",
    "lmstudio",
    "custom",
    "demo",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ModelRef {
    pub provider: String,
    pub model: String,
}

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ModelRefError {
    #[error("Use the form provider/model")]
    Incomplete,
    #[error("Unknown provider \"{0}\"")]
    UnknownProvider(String),
}

impl ModelRef {
    pub fn parse(text: &str) -> Result<Self, ModelRefError> {
        let (provider, model) = text.trim().split_once('/').ok_or(ModelRefError::Incomplete)?;
        if provider.is_empty() || model.is_empty() {
            return Err(ModelRefError::Incomplete);
        }
        if !PROVIDERS.contains(&provider) {
            return Err(ModelRefError::UnknownProvider(provider.to_string()));
        }
        Ok(Self {
            provider: provider.to_string(),
            model: model.to_string(),
        })
    }
}

impl ModelRef {
    /// The scripted Demo: no model runs, nothing is sent over the network, and nothing is clicked.
    pub fn demo() -> Self {
        Self {
            provider: "demo".into(),
            model: "scripted".into(),
        }
    }

    pub fn is_demo(&self) -> bool {
        self.provider == "demo"
    }

    /// The variables that tell the bridge which model to use.
    pub fn env(&self) -> [(String, String); 2] {
        [
            ("OPENSKYDIVE_PROVIDER".into(), self.provider.clone()),
            ("OPENSKYDIVE_MODEL".into(), self.model.clone()),
        ]
    }
}

impl std::fmt::Display for ModelRef {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}/{}", self.provider, self.model)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_the_provider_from_a_model_id_that_contains_a_slash() {
        let parsed = ModelRef::parse("openrouter/anthropic/claude-haiku-5.5").unwrap();
        assert_eq!(parsed.provider, "openrouter");
        assert_eq!(parsed.model, "anthropic/claude-haiku-5.5");
    }

    #[test]
    fn trims_surrounding_spaces() {
        assert_eq!(ModelRef::parse("  ollama/llama3 ").unwrap().model, "llama3");
    }

    #[test]
    fn rejects_incomplete_forms() {
        for text in ["", "openrouter", "openrouter/", "/model"] {
            assert_eq!(ModelRef::parse(text), Err(ModelRefError::Incomplete), "{text:?}");
        }
    }

    #[test]
    fn rejects_an_unknown_provider_and_names_it() {
        assert_eq!(
            ModelRef::parse("acme/model"),
            Err(ModelRefError::UnknownProvider("acme".into()))
        );
    }

    #[test]
    fn tells_the_bridge_the_provider_and_the_model() {
        let parsed = ModelRef::parse("ollama/llama3").unwrap();
        assert_eq!(
            parsed.env(),
            [
                ("OPENSKYDIVE_PROVIDER".to_string(), "ollama".to_string()),
                ("OPENSKYDIVE_MODEL".to_string(), "llama3".to_string())
            ]
        );
    }

    #[test]
    fn the_demo_model_parses_and_is_named() {
        let parsed = ModelRef::parse("demo/scripted").unwrap();
        assert_eq!(parsed, ModelRef::demo());
        assert!(parsed.is_demo());
        assert!(!ModelRef::parse("ollama/llama3").unwrap().is_demo());
    }

    #[test]
    fn formats_back_to_the_short_form() {
        let text = "openrouter/anthropic/claude-haiku-5.5";
        assert_eq!(ModelRef::parse(text).unwrap().to_string(), text);
    }
}
