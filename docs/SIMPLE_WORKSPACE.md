# Simplified mission workspace

The default route opens a single mission-oriented workspace after expert authentication. The existing detailed management interface is accessible at /?advanced=1.

- Folder pickers for Achats and Ventes, with a multi-file fallback.
- One instruction and one launch action. Company and month remain explicit to preserve accounting scope and avoid guessing.
- Contextual verification, fraud/protection and final report stages. The existing revision, fraud disposition and exact provider authorization gates remain authoritative. HV2 retains separate explicit consent controls inside the same stage; cloud dispatch is never automatic.
- A persistent activity panel reads durable case audit events, including parser selections and tool execution status. It does not expose model reasoning.
- The consolidated extracted dataset and fraud report are scoped logical JSON views over the encrypted database. No plaintext intermediate file is written by the server.
- Final explicit approval/release action uses both existing server operations and checks the workbook digest again before release.

The advanced browser acceptance suite uses the advanced route. The browser runner includes a default-workspace directory import, consolidated artifact and live event smoke scenario. It still needs to be executed with real Ollama before declaring this workspace accepted. Explicit JSON downloads are available only after opening the local artifact. OCR accuracy, real Ollama, cloud availability and accounting limitations are unchanged by the frontend redesign.
