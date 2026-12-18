package open_lgrc.ai.bias_enclave

import rego.v1

default allow := false

# Enforces ai.bias.ephemeral-enclave and ai.bias.necessity-log (EU AI Act Art. 4a(1)(d) and (f) safeguards):
# Special-category bias testing jobs must run inside an isolated zero-egress enclave
# with automated post-job cryptographic wipe enabled and an approved necessity record.
deny contains msg if {
    input.job_type == "special_category_bias_eval"
    input.enclave.egress_enabled == true
    msg := "BLOCK [ai.bias.ephemeral-enclave]: outbound network egress must be disabled during Art. 4a bias evaluation."
}

deny contains msg if {
    input.job_type == "special_category_bias_eval"
    not input.enclave.auto_wipe_on_exit
    msg := "BLOCK [ai.bias.ephemeral-enclave]: automated post-run cryptographic wipe is mandatory."
}

deny contains msg if {
    input.job_type == "special_category_bias_eval"
    count(trim_space(object.get(input, "strict_necessity_record_id", ""))) == 0
    msg := "BLOCK [ai.bias.necessity-log]: missing signed Art. 4a strict-necessity record ID."
}

allow if {
    count(deny) == 0
}
