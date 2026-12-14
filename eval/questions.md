# Evaluation questions (draft for review)

100 questions over the 1.5M-paper arXiv corpus. **Relevant paper IDs are not filled in yet**: after you approve or edit the questions, label 3 to 10 relevant `arxiv_id`s per question (blind to which model retrieved them). Split: **dev** (40) for tuning prompts and settings, **test** (60) held out for the final numbers. Paraphrase pairs share one relevance set and one split.

`Tool` is the fixed tool Mode A is expected to pick: `search` = `search_papers`, `filter` = `search_papers_in_categories`, `areas` = `research_areas_for_topic`. "None" questions should return no strong match; the correct behavior is to say so.

| ID | Type | Question | Tool | Filter | Split |
|---|---|---|---|---|---|
| D01 | direct | What are recent approaches to memory-efficient approximate nearest neighbor search in high dimensions? | search | | dev |
| D02 | direct | Which papers use contrastive learning to train sentence embeddings? | search | | test |
| D03 | direct | How are vision transformers applied to medical image segmentation? | search | | dev |
| D04 | direct | How is reinforcement learning from human feedback used to align language models? | search | | test |
| D05 | direct | Which graph neural network methods predict molecular properties? | search | | dev |
| D06 | direct | What methods exist for retrieval-augmented generation in question answering? | search | | test |
| D07 | direct | How does the surface code achieve quantum error correction? | search | | dev |
| D08 | direct | How are gravitational waves from binary black hole mergers detected and analyzed? | search | | test |
| D09 | direct | What approaches handle non-IID data in federated learning? | search | | dev |
| D10 | direct | How do diffusion models generate images? | search | | test |
| D11 | direct | How do deep learning models predict protein structure? | search | | dev |
| D12 | direct | What methods estimate causal effects from observational data? | search | | test |
| D13 | direct | How do distributed databases achieve fault tolerance and consensus? | search | | test |
| D14 | direct | How are transformers used for time series forecasting? | search | | test |
| D15 | direct | How do large language models perform few-shot in-context learning? | search | | dev |
| D16 | direct | What techniques make transformer attention more efficient for long sequences? | search | | test |
| D17 | direct | How are convolutional neural networks used for satellite image land-cover classification? | search | | dev |
| D18 | direct | What algorithms approximately solve the traveling salesman problem? | search | | test |
| D19 | direct | How is deep learning used for weather and climate forecasting? | search | | dev |
| D20 | direct | What are the properties of topological insulators? | search | | test |
| D21 | direct | How do researchers measure anisotropies in the cosmic microwave background? | search | | dev |
| D22 | direct | How is differential privacy applied to training neural networks? | search | | test |
| D23 | direct | What methods detect anomalies in multivariate time series? | search | | dev |
| D24 | direct | How do neural networks learn representations of source code? | search | | test |
| D25 | direct | What solutions exist for the sparse reward problem in reinforcement learning? | search | | dev |
| D26 | direct | How is automatic speech recognition done with end-to-end models? | search | | test |
| D27 | direct | What is known about circuit lower bounds and the P versus NP problem? | search | | test |
| D28 | direct | How is machine learning used to discover new materials? | search | | test |
| P01 | paraphrase (pair 1) | How can neural networks be made smaller without losing accuracy? | search | | dev |
| P02 | paraphrase (pair 1) | Model compression with pruning and quantization of deep networks | search | | dev |
| P03 | paraphrase (pair 2) | Teaching robots to grasp unfamiliar objects | search | | dev |
| P04 | paraphrase (pair 2) | Robotic manipulation of novel items using learned policies | search | | dev |
| P05 | paraphrase (pair 3) | Detecting fake or manipulated media | search | | test |
| P06 | paraphrase (pair 3) | Deepfake detection methods | search | | test |
| P07 | paraphrase (pair 4) | Ways to make language models forget specific training data | search | | test |
| P08 | paraphrase (pair 4) | Machine unlearning for large language models | search | | test |
| P09 | paraphrase (pair 5) | Making AI systems explain their decisions | search | | dev |
| P10 | paraphrase (pair 5) | Explainable artificial intelligence and feature attribution methods | search | | dev |
| P11 | paraphrase (pair 6) | Teaching computers to understand pictures and text together | search | | dev |
| P12 | paraphrase (pair 6) | Multimodal vision-language pretraining | search | | dev |
| P13 | paraphrase (pair 7) | Finding groups in data without labels | search | | test |
| P14 | paraphrase (pair 7) | Unsupervised clustering algorithms | search | | test |
| P15 | paraphrase (pair 8) | Speeding up the training of very large neural networks across many GPUs | search | | test |
| P16 | paraphrase (pair 8) | Parallelism strategies for distributed training of large models | search | | test |
| F01 | filter | Find cs.DB papers since 2023 about vector indexes in databases | filter | cs.DB, since 2023 | dev |
| F02 | filter | Find cs.CL papers since 2024 about long-context language models | filter | cs.CL, since 2024 | test |
| F03 | filter | Find cs.CV papers since 2023 about self-supervised pretraining for image representations | filter | cs.CV, since 2023 | dev |
| F04 | filter | Find cs.LG papers since 2022 about neural network scaling laws | filter | cs.LG, since 2022 | test |
| F05 | filter | Find cs.CR papers since 2023 about membership inference attacks on machine learning models | filter | cs.CR, since 2023 | dev |
| F06 | filter | Find astro-ph.CO papers since 2020 about measurements of the Hubble tension | filter | astro-ph.CO, since 2020 | test |
| F07 | filter | Find q-bio.NC papers since 2021 about neural population dynamics in decision making | filter | q-bio.NC, since 2021 | dev |
| F08 | filter | Find cs.DC papers since 2022 about GPU cluster scheduling for deep learning training | filter | cs.DC, since 2022 | test |
| F09 | filter | Find cs.IR papers since 2023 about dense retrieval for search engines | filter | cs.IR, since 2023 | dev |
| F10 | filter | Find cs.RO papers since 2022 about sim-to-real transfer for robot learning | filter | cs.RO, since 2022 | test |
| F11 | filter | Find stat.ML papers since 2021 about conformal prediction and uncertainty quantification | filter | stat.ML, since 2021 | dev |
| F12 | filter | Find quant-ph papers since 2022 about variational quantum algorithms | filter | quant-ph, since 2022 | test |
| F13 | filter | Find cs.SE papers since 2023 about large language models for code generation and program repair | filter | cs.SE, since 2023 | dev |
| F14 | filter | Find hep-th papers since 2020 about holographic entanglement entropy | filter | hep-th, since 2020 | test |
| F15 | filter | Find eess.AS papers since 2022 about neural speech enhancement and denoising | filter | eess.AS, since 2022 | dev |
| F16 | filter | Find econ.EM papers since 2020 about difference-in-differences estimators | filter | econ.EM, since 2020 | test |
| C01 | comparison | Compare HNSW and IVF indexes for vector search | search | | dev |
| C02 | comparison | How do transformers compare with state space models for sequence modeling? | search | | test |
| C03 | comparison | How does supervised pretraining compare with self-supervised pretraining for speech recognition? | search | | dev |
| C04 | comparison | What are the differences between Paxos and Raft? | search | | test |
| C05 | comparison | How does LoRA compare with full fine-tuning? | search | | test |
| C06 | comparison | How do decoder-only language models compare with encoder-decoder models? | search | | dev |
| C07 | comparison | Compare Adam and SGD for training deep networks | search | | test |
| C08 | comparison | Contrast classical and quantum approaches to optimization problems | search | | dev |
| C09 | comparison | How do exact and approximate nearest neighbor methods compare in accuracy and speed? | search | | test |
| C10 | comparison | Compare row-oriented and column-oriented storage for analytical databases | search | | test |
| A01 | aggregation | Which research areas work on reinforcement learning for robots? | areas | | dev |
| A02 | aggregation | Which arXiv categories publish on protein language models? | areas | | test |
| A03 | aggregation | Which fields study graph neural networks? | areas | | dev |
| A04 | aggregation | Which research areas cover differential privacy? | areas | | test |
| A05 | aggregation | Which areas study reasoning in large language models? | areas | | test |
| A06 | aggregation | Which communities work on quantum machine learning? | areas | | test |
| A07 | aggregation | Which research areas study diffusion models? | areas | | dev |
| A08 | aggregation | Which fields work on neural network interpretability? | areas | | test |
| A09 | aggregation | Which research areas apply machine learning to combinatorial optimization? | areas | | dev |
| A10 | aggregation | Which areas study exoplanet atmospheres? | areas | | test |
| A11 | aggregation | Which communities work on fairness in machine learning? | areas | | test |
| A12 | aggregation | Which areas study fault tolerance in distributed systems? | areas | | test |
| M01 | ambiguous | transformers | search | | dev |
| M02 | ambiguous | bias in models | search | | test |
| M03 | ambiguous | efficient inference | search | | test |
| M04 | ambiguous | stability of the system | search | | test |
| M05 | ambiguous | scaling | search | | dev |
| M06 | ambiguous | learning with noise | search | | test |
| M07 | ambiguous | optimal control | search | | test |
| M08 | ambiguous | memory | search | | test |
| N01 | none | What is the best hydration ratio for sourdough bread? | search | | dev |
| N02 | none | How did the grain supply work in the Roman Republic? | search | | test |
| N03 | none | Customer reviews of the iPhone 17 camera | search | | test |
| N04 | none | What are the opening hours of the Montreal Biodome? | search | | test |
| N05 | none | Clinical treatment guidelines for pediatric asthma in family practice | search | | test |
| N06 | none | How do I file taxes as a freelancer in Canada? | search | | dev |
| N07 | none | Who won the 2022 FIFA World Cup? | search | | test |
| N08 | none | Recipes for vegan lasagna | search | | test |
| N09 | none | Best hiking trails near Banff | search | | test |
| N10 | none | Reviews of electric scooters under 500 dollars | search | | test |

## Counts

| Type | Count | Dev | Test |
|---|---|---|---|
| direct | 28 | 12 | 16 |
| paraphrase | 16 | 8 | 8 |
| filter | 16 | 8 | 8 |
| comparison | 10 | 4 | 6 |
| aggregation | 12 | 4 | 8 |
| ambiguous | 8 | 2 | 6 |
| none | 10 | 2 | 8 |
| **Total** | **100** | **40** | **60** |

## Review notes

- Date filters assume the corpus reaches at least 2025; check the newest `published` date in the loaded table before labeling.
- N05 may still match some q-bio or physics.med-ph papers; if labeling finds real matches, replace it with a topic that has none.
- M01 to M08 have no single right answer: score whether the agent retrieves a sensible mix or asks for clarification.
- Mode B (generated SQL) is scored on the same questions; the `Tool` column only applies to Mode A.
- Labeling 100 questions at 3 to 10 papers each is the largest manual cost in the plan. The 40 dev questions only need labels once prompts are being tuned; the 60 test questions need them before the final run.
