# Post-it IA

Uma notinha flutuante para o Windows com chat de IA, ferramentas de atalho, timers, fila de tarefas e aprovação de ações arriscadas pelo celular. Feita em Python 3 + Tkinter, com chaves **gratuitas** que cada pessoa cria e guarda só no próprio PC.

> Marca: **Mizu**. Licença: MIT.

## O que faz

- **Chat de IA** (abre com `Win+Alt+Space`): abre programas e pastas, ajusta volume e mídia, tira print, cria timers, alarmes e notas, pesquisa na web, lê links e roda macros. Ações arriscadas (apagar, desligar, instalar) pedem confirmação.
- **Escolha do modelo:** Automático, só Gemini, só Groq ou só OpenRouter. A escolha fica salva.
- **Fila de tarefas:** mostra o que está *Agendado*, *Pendente* ou *Feito*, com botão para cancelar. Digite `fila` no chat, use o botão Fila ou o ícone da bandeja.
- **Aprovação no celular:** pelo app **ntfy** (grátis, sem conta), com os botões Permitir e Negar. Vale a primeira resposta; sem resposta em 90 segundos a ação é negada.
- **Ferramentas por atalho** (usam o texto, imagem ou link copiado): resumir e traduzir (Gemini), resposta rápida e comando de voz (Groq), perguntar a um modelo grátis (OpenRouter), pesquisa (Tavily, Exa), página para markdown (Firecrawl), e-mails de um domínio (Hunter), envio de imagem e print (Cloudinary), consulta de IP (Shodan InternetDB, sem chave).
- Timers, macros, player do Deezer e modo mini.

## Instalação

### Opção 1: instalador (recomendado)

Baixe `PostitIA-Compartilhavel-Setup.exe` na página de **Releases** e execute. Ele instala em `%LOCALAPPDATA%\PostitIA`, sem precisar de administrador, e cria os atalhos.

> **Aviso do Windows (SmartScreen):** enquanto o instalador não estiver assinado, o Windows pode mostrar "O Windows protegeu o computador". Clique em **Mais informações** e depois em **Executar assim mesmo**. Você pode conferir o código-fonte deste repositório antes de instalar.

### Opção 2: rodar pelo código-fonte

Requer Windows e Python 3.11 ou mais novo (com tkinter).

```powershell
git clone https://github.com/empresamizuboffi-glitch/postit-ia.git
cd postit-ia
pip install -r requirements.txt
python app\postit_ia.py
```

## Primeira execução e chaves grátis

Na primeira vez o app abre um assistente para você colar as **suas** chaves. Nenhuma chave vem junto com o programa, e todas ficam só no seu PC (pasta `.secrets` do app). Você só precisa das que quiser usar. Crie as chaves grátis aqui:

| Serviço | Para quê | Onde criar |
|---|---|---|
| Google Gemini | chat, visão, resumo, tradução | https://aistudio.google.com/apikey |
| Groq | respostas rápidas e voz | https://console.groq.com/keys |
| OpenRouter | modelos grátis | https://openrouter.ai/keys |
| Tavily | pesquisa na web | https://app.tavily.com/home |
| Exa | busca semântica | https://dashboard.exa.ai/api-keys |
| Firecrawl | página para markdown | https://www.firecrawl.dev/app/api-keys |
| Hunter | e-mails de domínios | https://hunter.io/api-keys |
| Cloudinary | envio de imagens | https://console.cloudinary.com/settings/api-keys |

Os limites gratuitos são de cada serviço e podem mudar.

### Aprovação no celular (ntfy)

1. Instale o app **ntfy** (App Store ou Google Play).
2. No Post-it IA: Configurações, aba **Celular**, **Criar meu tópico**.
3. No ntfy: **+**, cole o tópico (servidor `ntfy.sh`) e **Inscrever**.
4. Volte ao Post-it IA e toque em **Testar aprovação**.

Mantenha o tópico em segredo: quem souber o nome pode ver os avisos.

## Privacidade

Tudo roda no seu PC. O programa só fala com os serviços cujas chaves você colocar (e com o ntfy.sh, se ligar a aprovação no celular). Não há telemetria.

## Estrutura

```
app/          código do Post-it IA (postit_ia.py é o ponto de entrada)
installer/    scripts do instalador sem administrador
requirements.txt
```

Os ícones (`postit_icon.png` e `postit_ia.ico`) são gerados na primeira execução por `app/make_icons.py`. Os instaladores `.exe` e o Python embutido não ficam no repositório. Eles são gerados e publicados nas Releases.

## Licença

[MIT](LICENSE)
