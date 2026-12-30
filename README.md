# Retenções

Sistema para consultar regras, apurar e auditar retenções sobre serviços entre pessoas jurídicas privadas.

**Estado atual:** R1 a R6 calculam conforme o parecer de conferência de 30/12/2026. R4 (4,65% em janeiro e fevereiro de 2027) calcula com aviso de interpretação e código de receita pendente. Dado ausente, hipótese não conferida ou caso especial deixa a nota "em aberto", nunca em zero.

A nota é identificada por tomador, prestador, número e ano de emissão. O limite de R$ 10,00 do IRRF considera a soma do dia entre notas lançadas do mesmo prestador e tomador, incluídas as filiais; nota já gravada é refeita, com histórico, quando a soma muda a sua conclusão. O ISS não é apurado nas notas; a retenção nas capitais pode ser consultada no painel.

## Organização

- `retencoes/dados/regras.json`: parâmetros legais, separados do código, com vigência, fundamento e situação.
- `retencoes/regras.py`: leitura e validação das regras e de suas vigências.
- `retencoes/cadastros.py`: tomador, prestador, contrato, nota e pagamento.
- `retencoes/motor.py`: apuração em aritmética decimal, com cópia da regra aplicada em cada resultado.
- `retencoes/prazos.py`: vencimento no dia 20, com antecipação bancária.
- `retencoes/auditoria.py`: confronto entre o que foi retido e o que foi apurado.
- `retencoes/armazenamento.py`: gravação por escritório, histórico inalterável de apurações e registro de acessos.
- `retencoes/importacao.py`: leitura da planilha de notas em CSV.
- `retencoes/consulta.py`: consulta sem nota, por serviço, regime e tributo; `dados/lc116.json` traz a lista da LC nº 116/2003, e `dados/codigos-lc116.json`, a ligação de cada código com as retenções, que é interpretação.
- `retencoes/revisao.py`: publica só a consulta e as regras, com senha (`RETENCOES_REVISAO_SENHA`) e sem notas.
- `retencoes/quadro.py`: quadro de um código em todos os regimes de prestador e tomador, e fechamento do simulador (retenções, líquido e comparação com o que a nota reteve).
- `retencoes/nfse.py`: leitura do XML da NFS-e (leiaute nacional e ABRASF) para auditoria. O arquivo não é gravado, e nome, CNPJ e número não são usados.
- `retencoes/danfse.py` e `retencoes/extrator_pdf.py`: leitura da nota em PDF no modelo nacional (DANFSe), em processo separado e com limites. O que não é lido com segurança fica em branco. PDF digitalizado e modelos municipais são recusados.
- `retencoes/iss.py`: consulta do ISS nas capitais; `dados/iss.json` traz as normas nacionais e as de cada Município. O que não foi lido em fonte oficial aparece como “Não conferido”.
- `retencoes/web.py`, `telas/` e `estilo/`: telas de notas, importação, regras, histórico e memória de cálculo.

## Abrir o sistema

`pip install -r requirements.txt` instala o necessário. `python3 -m retencoes.administrar demonstracao` abre em http://localhost:5000 uma demonstração com dados e regras fictícios e informa a senha de entrada.

Para uso real, defina `RETENCOES_CHAVE` (ao menos 32 caracteres aleatórios) e `RETENCOES_BANCO` (caminho do banco), crie o acesso com `python3 -m retencoes.administrar criar-acesso EMAIL --novo-escritorio NOME` e sirva `retencoes.web:criar()` por um servidor WSGI atrás de HTTPS. O banco contém dados de clientes: exige disco cifrado e cópia de segurança.

## Ativar uma regra

A regra só passa a `conferida` com texto oficial, responsável e data da conferência, vigência, alíquotas, critério temporal, arredondamento e condições preenchidos. Falta de qualquer deles impede a leitura do arquivo. Mudança legal gera nova versão com nova vigência; a versão anterior permanece.

## Testes

Com as dependências instaladas: `python3 -m unittest discover -s testes -t .`

Os testes usam empresas fictícias. Os de regras reais refazem os exemplos do documento-base e os casos de fronteira do parecer.
