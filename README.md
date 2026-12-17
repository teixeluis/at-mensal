# AT mensal

Cliente Python para comunicar a inexistência de faturação no [e-Fatura](https://faturas.portaldasfinancas.gov.pt/registarTotaisMensaisForm.action). Usa HTTPS diretamente e cria uma sessão nova em cada execução. Para simular ou enviar, o período é sempre o **mês civil anterior em Europe/Lisbon**. Em janeiro trata dezembro do ano anterior.

O cliente consulta se já existe uma declaração para esse mês. **Não verifica se emitiste documentos.** Só atives o envio automático enquanto puderes confirmar a declaração em todas as execuções. Consulta as [perguntas frequentes da AT](https://info.portaldasfinancas.gov.pt/pt/apoio_contribuinte/questoes_frequentes/pages/faqs-00627.aspx) sobre os documentos abrangidos.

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

## Simular sem submeter

```sh
python3 at_http.py testar
```

Este comando autentica-se no portal e consulta o mês. Se não existir uma declaração, verifica o formulário e mostra o texto da confirmação. Não envia nem anula declarações.

## Enviar uma declaração real

A opção `--confirmo-nao-emissao` equivale a assinalar a caixa de confirmação da AT. Ao usá-la, declaras que no mês indicado não emitiste documentos sujeitos à obrigação de comunicação abrangida pela declaração.

```sh
python3 at_http.py enviar --confirmo-nao-emissao
```

O cliente consulta o estado antes de enviar e volta a consultá-lo após o envio. Se a comunicação já existir, termina sem a repetir. Não recupera meses em atraso.

## Agendamento e Home Assistant

O agendamento é externo. Configura o agendador para executar o comando uma vez por mês, por exemplo no dia 1 às 09h00 de Lisboa. O ambiente que executa o processo precisa de acesso ao Python, ao script, às credenciais e a um diretório persistente para o estado.

Exemplo de **simulação** com caminhos absolutos no ambiente de execução. Adapta os caminhos à tua instalação.

```sh
python3 /opt/at-mensal/at_http.py testar \
  --ficheiro /run/secrets/at-mensal.json \
  --dados /var/lib/at-mensal
```

Para ativar o envio, substitui `testar` por `enviar --confirmo-nao-emissao`. A confirmação passa a aplicar-se a cada execução. Desativa a automação se começares a emitir documentos. Configura uma notificação para falhas e evita repetições automáticas em caso de dúvida.

Sem `--dados`, o cliente usa a pasta `data/` junto ao ficheiro de credenciais. Usa sempre o mesmo diretório privado e persistente, inclusive após recriar um contentor. O cliente guarda um ficheiro por NIF e mês para impedir tentativas duplicadas.

## Resultados e falhas

O cliente escreve JSON na saída padrão. Uma execução bem-sucedida termina com código 0. Em caso de erro de execução, devolve a chave `erro` e código 1. Argumentos inválidos produzem a ajuda de utilização e código 2.

| Estado | Significado |
| --- | --- |
| `formulario_login_identificado` | O formulário público está acessível. |
| `ficheiro_criado` | As credenciais foram guardadas localmente. |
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
