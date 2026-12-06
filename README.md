# Porteiro Inteligente

Protótipo local para Windows. Exibe o vídeo da webcam, desenha um retângulo verde ao redor de cada rosto frontal detectado e permite cadastrar e reconhecer pessoas pelo rosto.

## Instalar no PowerShell

Na pasta do projeto, com o Python instalado, execute:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Os comandos usam diretamente o Python do ambiente virtual, então você pode executá-los sem ativar o ambiente.

Se já instalou a versão anterior do projeto, remova o pacote antigo antes de instalar as dependências novas. As duas edições do OpenCV fornecem o mesmo módulo `cv2`.

```powershell
.\.venv\Scripts\python.exe -m pip uninstall -y opencv-python
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Testar com a webcam USB

1. Conecte a webcam USB e feche outros aplicativos que estejam usando a câmera.
2. Execute o comando abaixo. Se aparecer a imagem da câmera integrada, tente o segundo comando para selecionar o índice 1.

   ```powershell
   .\.venv\Scripts\python.exe .\porteiro.py
   # Em um computador com mais de uma câmera, tente outro índice.
   .\.venv\Scripts\python.exe .\porteiro.py --camera 1
   ```

3. Fique de frente para a câmera em um lugar bem iluminado e confira se aparece um retângulo verde. Se houver duas pessoas de frente para a câmera, confira se cada rosto detectado recebe seu próprio retângulo.
4. Com a janela do vídeo em foco, pressione **Q** e confira se ela fecha.

Se a câmera não abrir, teste outro índice (`0`, `1`, `2` etc.) e confira se o acesso à câmera está habilitado para aplicativos da área de trabalho nas configurações de privacidade do Windows.

## Cadastrar uma pessoa

Feche a janela anterior com **Q** e execute o comando abaixo no PowerShell. Substitua `Nome da pessoa` pelo nome desejado. Se sua webcam USB usa outro índice, acrescente `--camera 1` ou o índice correspondente.

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --cadastrar "Nome da pessoa"
```

Com a janela do vídeo em foco e apenas um rosto com retângulo verde, pressione **C**. O PowerShell confirma a gravação e mostra o total de amostras para aquele nome. Capture de 5 a 10 amostras, variando ligeiramente o ângulo e a iluminação entre elas. Pressione **Q** para sair.

O programa recorta o rosto da imagem original e grava o PNG junto com o nome no banco local `cadastros.sqlite3`, criado na primeira captura bem-sucedida. Se executar o comando novamente com o mesmo nome, as novas amostras se somam às anteriores.

## Testar o reconhecimento ao vivo

Feche a janela anterior com **Q** e execute:

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --reconhecer
```

Acrescente `--camera 1` se esse for o índice da sua webcam USB. Testem primeiro uma pessoa de cada vez e depois as duas juntas. Se possível, testem também com alguém sem cadastro e confiram se aparece **Desconhecido**. Pressione **Q** para sair.

1. O programa lê as amostras do SQLite em modo somente leitura e filtra os recortes em que não encontra exatamente um rosto.
2. Ele redimensiona as imagens em tons de cinza para 128 × 128 pixels e treina um modelo LBPH em memória. Cada nome recebe um número que o modelo usa como rótulo.
3. Para cada rosto detectado na webcam, o programa aplica o mesmo redimensionamento e pede uma previsão ao modelo. Se a distância até a amostra mais próxima exceder o limite inicial de 74, a janela mostra **Desconhecido**. A distância é uma medida de diferença entre os padrões de textura e não representa uma porcentagem de confiança.

## Testar o cumprimento no alto-falante

Use o mesmo comando `--reconhecer` com o volume do Windows ligado. Após cinco quadros consecutivos com o mesmo nome reconhecido, o Windows diz **“Olá, [nome]!”**. Se duas pessoas forem reconhecidas, os cumprimentos saem em sequência. O programa usa uma voz instalada em português do Brasil quando disponível e, nos demais casos, usa a voz padrão do Windows.

1. Fique diante da câmera até ouvir o cumprimento. Continue no quadro por mais alguns segundos e confira que ele toca apenas uma vez.
2. Saia do quadro por pelo menos 10 segundos e volte. O cumprimento deve tocar de novo após a confirmação do nome. O relógio conta o tempo desde o último quadro em que o nome foi reconhecido.
3. Pressione **Q** para fechar o vídeo. Uma fala que já começou pode terminar após o fechamento.

A classe `Cumprimentos` mantém uma contagem de quadros consecutivos e o horário da última detecção de cada pessoa já cumprimentada. A síntese de voz do Windows (SAPI) roda em uma tarefa separada, enquanto o laço principal continua lendo a câmera.

## Personalizar as interações

Para cadastrar outra pessoa, informe seu nome e os módulos desejados. Pressione **C** para salvar cada amostra e **Q** para sair. Os módulos são gravados no SQLite junto com a primeira amostra.

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --cadastrar "Ana" --modulos saudacoes historico despedida
```

Para atualizar uma pessoa já cadastrada, use o nome exato do cadastro. O comando substitui a lista anterior. Para limpar a lista, deixe `--modulos` vazio.

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --editar-perfil "Ana" --modulos festa despedida
```

Edite `modulos_interacao.json` para incluir módulos ou frases. Use `{nome}` onde quiser inserir o nome da pessoa.

- **Chegada (`chegada`)** escolhe uma frase entre os módulos atribuídos quando a visita é confirmada. Sem frase de chegada, o programa diz “Olá, [nome]!”.
- **Permanência (`permanencia`)** escolhe uma frase espontânea enquanto a pessoa estiver sendo reconhecida. `intervalo_segundos` define o intervalo mínimo por pessoa, contado desde a chegada ou desde que a última frase espontânea foi agendada. O padrão é 60 segundos. Se o áudio estiver ocupado, espera até ficar livre.
- **Saída (`saida`)** escolhe uma frase após 10 segundos sem reconhecer a pessoa. A webcam precisa continuar aberta para detectar a saída.

Quando há mais de uma opção no mesmo evento, o programa sorteia uma frase e evita repetir a última. Reinicie o modo `--reconhecer` para aplicar alterações nos módulos ou perfis.

### Escolher entre normal, festa e moradores

Inclua no mesmo perfil os módulos que a pessoa pode usar nos dois momentos. Por exemplo:

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --editar-perfil "Ana" --modulos saudacoes historico despedida festa brincadeira brincadeira_mulheres
```

O reconhecimento abre no modo normal por padrão. Para uma festa, feche a janela com **Q** e rode:

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --reconhecer --modo festa
```

Para voltar ao modo normal, use `--reconhecer --modo normal`. O modo selecionado aparece no título da janela.

| Modo | Chegada | Permanência | Saída |
| --- | --- | --- | --- |
| Normal | `saudacoes` | `historico` | `despedida` |
| Festa | `festa` | `historico`, `festa`, `brincadeira`, `brincadeira_homens` ou `brincadeira_mulheres` | `festa` agradece pela presença |
| Moradores | Saudação de Ireide ou Neto | Frases de Ireide ou Neto | Despedida de Ireide ou Neto |

O módulo `historico` usa `{historico}` para citar a data e a hora do encontro anterior. Se for a primeira visita no banco, a fala informa isso.

Para o modo moradores, atribua `minha_esposa` à Ireide e `morador_neto` ao Neto usando o nome exato de cada cadastro. Inclua na lista também os módulos que quiser manter para os demais modos. Depois, rode:

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --reconhecer --modo moradores
```

O campo `modos` no JSON define onde cada módulo pode tocar. Se esse campo for omitido, o módulo fica disponível em todos os modos. Os módulos opcionais `criancas` e `esposa_dos_amigos` ficam disponíveis em festa e normal, respectivamente.

## Consultar o histórico de encontros

O modo `--reconhecer` registra um encontro quando confirma uma nova visita, no mesmo momento em que agenda o cumprimento. O nome, a data e a hora ficam na tabela `encontros` do arquivo local `cadastros.sqlite3`. A tabela é criada no primeiro encontro registrado.

Para testar, seja reconhecido, fique diante da câmera por alguns segundos e pressione **Q**. Depois, consulte o histórico no PowerShell:

```powershell
.\.venv\Scripts\python.exe .\porteiro.py --historico
```

O comando funciona com a câmera fechada e mostra os encontros mais recentes primeiro no horário local do Windows. Permanecer diante da câmera gera um único registro. Se você sair por pelo menos 10 segundos e for reconhecido novamente, aparece outro registro.

## Entenda o código passo a passo

1. **Entrada do programa.** Quando você executa `porteiro.py` diretamente, `__name__` vale `"__main__"` e o último bloco chama `main()`. A função usa `argparse` para ler `--camera` como um inteiro. Se você omitir a opção, ela usa `0`.
2. **Detector.** `Path` monta o caminho do XML incluído no OpenCV. `CascadeClassifier` carrega o modelo para detectar rostos frontais. `empty()` verifica se o carregamento falhou.
3. **Captura.** `VideoCapture` abre a câmera pelo índice. A cada passagem do `while`, `camera.read()` devolve dois valores, que atribuímos de uma vez a `sucesso` e `quadro`.
4. **Detecção.** `cvtColor` cria uma versão em tons de cinza. `detectMultiScale` procura rostos de tamanhos diferentes. `scaleFactor=1.1` define um passo de 10% entre escalas, `minNeighbors=5` filtra candidatos com pouco apoio de detecções vizinhas e `minSize=(30, 30)` define o tamanho mínimo em pixels.
5. **Desenho.** O `for` desempacota cada detecção em `x`, `y`, `largura` e `altura`. `rectangle` usa dois cantos opostos para desenhar no quadro colorido. O OpenCV usa a ordem azul, verde, vermelho, então `(0, 255, 0)` produz verde.
6. **Janela e saída.** `imshow` apresenta o quadro. `waitKey(1)` processa eventos da janela e lê o código de uma tecla. `ord()` devolve o código de um caractere. Se o código corresponder a `q` ou `Q`, `break` encerra o laço. O botão de fechar da janela também encerra o vídeo.
7. **Limpeza.** O bloco `finally` executa ao sair do `try`, inclusive quando ocorre um erro. `release()` libera a câmera e `destroyAllWindows()` fecha as janelas do OpenCV.

[Tutorial de detecção do OpenCV](https://docs.opencv.org/3.4.20/db/d28/tutorial_cascade_classifier.html)
