# AT mensal

Cliente Python para comunicar a inexistência de faturação no [e-Fatura](https://faturas.portaldasfinancas.gov.pt/registarTotaisMensaisForm.action). Usa HTTPS diretamente e cria uma sessão nova em cada execução. Para simular ou enviar, o período é sempre o **mês civil anterior em Europe/Lisbon**. Em janeiro trata dezembro do ano anterior.

O cliente consulta as comunicações existentes e os documentos emitidos que estão visíveis no e-Fatura. **Uma consulta vazia não exclui documentos ainda por comunicar ou processar.** Só atives o envio automático enquanto puderes confirmar a declaração em todas as execuções. Consulta as [perguntas frequentes da AT](https://info.portaldasfinancas.gov.pt/pt/apoio_contribuinte/questoes_frequentes/pages/faqs-00627.aspx) sobre os documentos abrangidos.

## Requisitos

- Python 3.9 ou posterior num sistema POSIX, como Linux, com permissões Unix para os ficheiros.
- Certificados de confiança do sistema e dados de fusos horários com Europe/Lisbon. Em imagens Linux mínimas, verifica se estão disponíveis os pacotes `ca-certificates` e `tzdata`.
- Acesso HTTPS a `www.acesso.gov.pt` e `faturas.portaldasfinancas.gov.pt`.

O cliente usa apenas a biblioteca padrão. Basta copiar `at_http.py` para a máquina de execução. Dispensa instalação com pip, navegador e ambiente gráfico.

## Primeira execução

Na pasta do script, verifica o acesso público sem usar credenciais.

```sh
python3 at_http.py publico
```

Se já tens um ficheiro `credentials.json`, reutiliza-o. Caso contrário, executa uma vez num terminal interativo.

```sh
python3 at_http.py configurar
```

O comando pede o NIF e a senha e cria `credentials.json` junto ao script. Não substitui ficheiros existentes. A senha fica em texto simples. Mantém o ficheiro fora do controlo de versões e acessível apenas à conta de execução, com permissões `600`. Se o copiares para outra máquina, verifica o proprietário e as permissões no destino.

## Consultar o histórico

A operação `consultar` lê a [consulta de comunicações da AT](https://faturas.portaldasfinancas.gov.pt/consultarComunicacaoInexistenciaFaturacao.action). Não envia nem anula comunicações. Sem filtros percorre todos os anos disponíveis no portal.

```sh
python3 at_http.py consultar
python3 at_http.py consultar --ano 2026
python3 at_http.py consultar --mes 2026-11
```

O filtro refere-se ao mês de faturação, mesmo que a comunicação tenha sido feita no mês seguinte. Exemplo fictício para novembro de 2026.

```json
{
  "estado": "historico",
  "total": 1,
  "comunicacoes": [
    {
      "ano_mes_comunicacao": "2026/11",
      "data_comunicacao": "2026-12-01 09:00:00",
      "data_situacao": "2026-12-01 09:00:00",
      "situacao": "Registada"
    }
  ]
}
```

Os registos aparecem por mês de faturação decrescente e, dentro de cada mês, pela data de situação mais recente primeiro. Para validar uma entrega, verifica a `situacao` das linhas do mês. Uma comunicação anulada também pode constar do histórico.

Uma consulta sem resultados devolve `total: 0` e uma lista vazia. Se o ano não estiver disponível ou a AT devolver menos linhas do que o total indicado, o comando devolve erro.

## Listar faturas emitidas

Consulta a classe Fatura da página [Documentos emitidos](https://faturas.portaldasfinancas.gov.pt/consultarDocumentosEmitente.action). As duas datas são obrigatórias e inclusivas. Para consultar um único dia, usa a mesma data nos dois argumentos.

    python3 at_http.py faturas --inicio 2026-11-01 --fim 2026-11-30

O JSON inclui `inicio`, `fim`, `data_processamento`, `total` e `faturas`. Cada linha inclui número, ATCUD, adquirente, data de emissão, tipo, total, IVA, base tributável e situação. Evita guardar a saída em registos públicos. Se a AT limitar o número de linhas, o comando devolve erro. Divide o intervalo em períodos menores.

## Simular sem submeter

```sh
python3 at_http.py testar
```

Este comando autentica-se no portal e consulta o mês. Se não existir uma declaração, verifica o formulário e os documentos emitidos antes de mostrar o texto da confirmação. Não envia nem anula declarações.

## Enviar uma declaração real

A opção `--confirmo-nao-emissao` equivale a assinalar a caixa de confirmação da AT. Ao usá-la, declaras que no mês indicado não emitiste documentos sujeitos à obrigação de comunicação abrangida pela declaração.

```sh
python3 at_http.py enviar --confirmo-nao-emissao
```

O envio consulta primeiro a comunicação do mês anterior. Se já existir, termina com código 1. Caso contrário, consulta todos os dias do mês, incluindo o primeiro e o último. Verifica as três classes da página (faturas, documentos de conferência e recibos), incluindo recibos verdes, sem excluir linhas pela situação. Qualquer registo bloqueia o envio.

Só avança se as três respostas estiverem completas, sem avisos nem erros, com zero linhas e uma data de processamento posterior ao mês. Os pedidos são espaçados por seis segundos. Uma recusa HTTP 429 interrompe a execução sem repetição automática. Após o envio, volta a consultar a comunicação. Não recupera meses em atraso.

Os bloqueios devolvem código 1, `envio_tentado: false`, o mês e o motivo em `erro`. O campo `estado` distingue `ja_declarado`, `faturas_emitidas`, `documentos_emitidos` e `consulta_inconclusiva`. A simulação continua a devolver código 0 se o mês já estiver declarado.

## Agendamento e Home Assistant

O [pacote at_mensal.yaml](home-assistant/at_mensal.yaml) agenda o **envio real no dia 1 às 09h00**, na hora local do Home Assistant. Configura o fuso horário para `Europe/Lisbon`. Cada envio agendado confirma a não emissão no mês anterior. Desativa a automação se deixares de poder confirmar essa declaração.

1. Na pasta de configuração do Home Assistant, cria `/config/at-mensal/` e copia para lá `at_http.py` e `credentials.json`. O ficheiro de credenciais deve pertencer ao utilizador que executa o Home Assistant Core e ter permissões `600`. Protege também as cópias de segurança. Mantém `/config/at-mensal/data/` persistente e gravável.
2. Copia o pacote para `/config/packages/at_mensal.yaml`. Se já usas `packages: !include_dir_named packages`, basta colocar o ficheiro nessa pasta. Caso contrário, inclui o pacote em `configuration.yaml`, dentro da secção `homeassistant` existente. Evita duplicar chaves.

   ```yaml
   homeassistant:
     packages:
       at_mensal: !include packages/at_mensal.yaml
   ```

3. Verifica a configuração e reinicia o Home Assistant. **O agendamento fica ativo ao carregar o pacote.** Não mantenhas outro agendador para o mesmo envio.
4. Abre a automação **AT mensal — comunicar inexistência de faturação** e escolhe **Executar ações**. Este teste manual usa `testar`, mesmo no dia 1. Verifica a notificação persistente. A ação direta `shell_command.at_mensal_enviar` faz um envio real e não deve ser usada para testar.

O comando corre no ambiente do Home Assistant Core. Se o teu diretório de configuração não for `/config`, ajusta os dois comandos no pacote. O script guarda o estado por NIF e mês em `data/` junto das credenciais, a menos que indiques `--dados`.

A automação notifica o resultado no Home Assistant. Se estiver desligado às 09h00 do dia 1, não há recuperação automática. O [shell_command](https://www.home-assistant.io/integrations/shell_command/) tem um limite de 60 segundos. Em caso de interrupção ou erro, consulta o histórico antes de repetir a operação.

## Resultados e falhas

O cliente escreve JSON na saída padrão. Uma execução bem-sucedida termina com código 0. Em caso de erro de execução, devolve a chave `erro` e código 1. Argumentos inválidos produzem a ajuda de utilização e código 2.

| Estado | Significado |
| --- | --- |
| `formulario_login_identificado` | O formulário público está acessível. |
| `ficheiro_criado` | As credenciais foram guardadas localmente. |
| `faturas` | Consulta de faturas concluída. |
| `historico` | Consulta concluída. A lista inclui as situações devolvidas pela AT. |
| `simulacao` | O formulário foi validado sem envio. |
| `ja_declarado` | A AT já tem uma declaração para o mês. Não houve novo envio. |
| `confirmado` | A consulta após o envio confirmou a existência da declaração. |

Se uma tentativa ficar `pendente`, verifica a entrega em **e-Fatura → Emitente → Comunicação mensal por inexistência de faturação → Consultar**. Não apagues o registo para forçar uma repetição. Se faltar a comunicação, conclui-a manualmente. O estado local não serve de comprovativo.

O cliente depende dos formulários do portal. Uma alteração da página, um aviso ou um pedido de segundo fator pode interromper a execução.

## Testes locais

```sh
python3 -m unittest -v test_at_http
```

Os testes usam respostas simuladas e dispensam credenciais e acesso à rede. O login, o histórico e a consulta mensal foram validados no portal. A submissão foi testada apenas com respostas simuladas.
