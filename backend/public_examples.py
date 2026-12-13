"""The same public case metadata for the API and GitHub Pages."""


def public_examples(cases: list[dict]) -> list[dict]:
    examples = []
    for item in cases:
        contract_id = item.get("contract_id", "fifo")
        public = {"id": item["id"], "contractId": contract_id}
        if contract_id == "arbiter":
            public["requesters"] = item["requesters"]
        else:
            public.update({"dataWidth": item["data_width"], "depth": item["depth"]})
        examples.append(public)
    return examples
