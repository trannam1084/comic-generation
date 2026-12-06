"""Immutable model selection; import never loads inference libraries or weights."""
from types import MappingProxyType

QWEN_MODELS = MappingProxyType({
    'qwen3b': ('Qwen/Qwen2.5-3B-Instruct', 'aa8e72537993ba99e69dfaafa59ed015b17504d1'),
    'qwen7b': ('Qwen/Qwen2.5-7B-Instruct', 'a09a35458c702b33eeacc393d103063234e8bc28'),
})
FLUX_MODEL_ID = 'black-forest-labs/FLUX.1-schnell'
FLUX_REVISION = '169573f54945f633efbe126a40a5676b4228363c'


def qwen_model(profile):
    if type(profile) is not str or profile not in QWEN_MODELS:
        raise ValueError('story_model_profile phải là qwen3b hoặc qwen7b.')
    return QWEN_MODELS[profile]


def qwen_quantization(profile, value=None):
    qwen_model(profile)
    if value is None:
        return 'bnb4' if profile == 'qwen7b' else 'none'
    if type(value) is not str or value not in {'none', 'bnb4'}:
        raise ValueError('story_quantization phải là none hoặc bnb4.')
    return value
