# Porteiro Inteligente

## Abrir o aplicativo desktop

No PowerShell, após instalar as dependências, execute:

```powershell
.\.venv\Scripts\pythonw.exe .\desktop.pyw
```

A abertura exibe uma apresentação breve e passa para o Início maximizado. Use **Play** para ver todas as câmeras em um mosaico maximizado e **Stop** para encerrar a operação. Na Home, o indicador de sensor fica verde para presença, vermelho para ausência e cinza para sensor indisponível ou sem vínculo. As configurações de perfil são feitas em **Ambientes** e passam a valer no próximo Play.

Em **Atividade por ambiente**, abaixo da lista de câmeras, acompanhe as etapas da entrada e as falas em cada cômodo. Em **Histórico → Interações**, o texto fica **verde** ao aguardar ou reproduzir, **preto** após concluir a fala, **cinza** após cancelamento ou interrupção e **vermelho** em caso de falha de áudio.

Para criar um atalho no Windows, use como destino os caminhos completos do `pythonw.exe` e de `desktop.pyw` e selecione `porteiro.ico` em **Alterar ícone**.

No mosaico, cada vídeo é exibido como uma miniatura proporcional, sem cortes. O espaço livre em volta da imagem permite visualizar câmeras verticais e horizontais na mesma janela.

- **Pessoas** inclui nome, apelido, relação, observações, caixas de seleção para os modos e captura facial. Selecione uma pessoa e clique em **Capturar rosto** para escolher uma câmera cadastrada ou a webcam local. Mantenha apenas um rosto no enquadramento. A janela salva 20 fotos com um intervalo de pelo menos meio segundo e fecha sozinha. Os recortes novos aparecem em **Ver fotos** junto das amostras anteriores.
- **Câmeras** inclui vídeo, áudio e configuração ONVIF. Em **Vídeo**, clique em **Escolher câmera do Windows**, selecione a webcam pelo nome e use **Testar vídeo** antes de salvar. Se duas webcams tiverem o mesmo nome, a lista mostra também o índice para distingui-las. Para uma câmera Wi-Fi, informe a URL RTSP fornecida pelo equipamento. Após configurar ONVIF, use as setas ao lado da prévia para mover a câmera.
- **Perfil** define os dias, o início, o fim e os modos disponíveis. O intervalo é configurado em minutos por modo, como `0,5` para 30 segundos. A próxima frase só pode começar depois de cumprir o intervalo do seu modo, contado do fim da última frase de qualquer modo no mesmo ambiente. Se duas frases ficarem prontas no mesmo horário, a maior prioridade fala primeiro. Horários iguais liberam o dia inteiro. Uma faixa que passa da meia-noite usa o dia de início. Desmarque **Permitir áudio** para acompanhar a presença em silêncio.
- **Modos e frases** reúne as falas de cada modo em uma lista. Digite uma frase por linha. Use `{nome}` ou `{historico}` para incluir o nome e a visita anterior.
- **Histórico** registra a entrada e a saída com a câmera que confirmou o evento. Uma câmera de permanência pode confirmar a chegada se a de entrada ainda não tiver confirmado. Quando há câmera de saída configurada, a visita fica aberta até ser reconhecida nela. Sem câmera de saída, a visita termina por ausência. Excluir uma pessoa remove suas amostras e seu perfil e preserva as linhas históricas.

Em **Pessoas**, use **Ver fotos** em um cadastro validado ou **Ver rostos** em uma pendência. A galeria mostra até 120 fotos por página. Clique nas fotos para selecioná-las e use **Excluir fotos** no canto inferior direito. Reinicie a operação para o reconhecimento carregar as amostras atualizadas.

Em **Áudio → Novo dispositivo**, selecione **Microfone** ou **Alto-falante** antes de abrir a lista do Windows. Em **Câmeras → Áudio**, vincule os dispositivos diretamente à câmera ou deixe que ela use os dispositivos do seu ambiente. Use **Testar microfone** e depois **Ouvir teste** para ouvir a gravação temporária pela saída padrão do Windows.

Em **Ambientes**, marque um ou mais perfis e configure o sensor, as câmeras e o áudio. Cada perfil segue seus dias e horários. Se dois perfis com áudio permitido coincidirem, os modos de ambos ficam elegíveis e um modo compartilhado usa o menor intervalo. Em **Modos e prioridades**, marque quais desses modos podem falar no ambiente e defina a prioridade de cada um. Prioridades iguais seguem a ordem da fila de áudio. Marque **Receber avisos da entrada neste alto-falante** nos ambientes que devem receber avisos.

Na entrada, o atendimento começa quando o sensor indica presença e a câmera confirma visualmente uma pessoa. O porteiro pede que ela olhe para a câmera até três vezes. Se o rosto for reconhecido durante o atendimento, a conversa em curso é interrompida e o porteiro agradece usando o nome cadastrado.

Para um rosto desconhecido, diga o nome após o bipe ou toque no campo de nome no Android durante o pedido. Por padrão, há 12 segundos de espera inicial, 45 segundos a partir do toque para enviar e 10 segundos para confirmar. Diga **sim** ou **não**, ou toque no botão correspondente. Se disser não, o porteiro volta a pedir o nome. Há até três tentativas por etapa. O administrador pode editar frases e tempos em **Atendimento na entrada**. Use **Stop** e **Play** para aplicar.

Com **Permitir cadastro automático** habilitado, são coletadas até 20 fotos distintas. Mantenha o rosto visível até o fim para completar a captura. Se o rosto sair da imagem antes disso, o registro fica com as amostras válidas obtidas. O cadastro fica pendente de revisão com o nome confirmado ou **Não identificado N**. Sem um nome confirmado, o aviso aos moradores é genérico.

Os outros modos da entrada aguardam a conclusão do atendimento, incluindo a resposta na porta, os avisos aos moradores e a pausa final de três segundos por padrão. A pausa e as frases de aviso podem ser editadas em **Atendimento entrada**. Uma nova chamada da mesma câmera só pode começar três minutos depois do encerramento.

Depois da resposta na porta, o aplicativo repete **três vezes** o aviso nos alto-falantes dos ambientes com avisos habilitados e dentro do horário do perfil. Saídas iguais recebem um único conjunto de três avisos. O aviso cita o nome quando a pessoa é reconhecida ou confirma o nome durante o cadastro. Se as tentativas terminarem sem confirmação, o aviso informa que há uma pessoa aguardando.

Enquanto vê um único rosto desconhecido, o sistema recolhe até 20 imagens para revisão. O áudio é transcrito em memória e descartado. Se o rosto for reconhecido durante a coleta, o sistema cancela a pendência e segue com a recepção da pessoa cadastrada. As demais amostras ficam em **Pessoas → Cadastro pendente**, onde é possível corrigir o nome e validar ou excluir o cadastro.

Para transcrever o nome em outra instalação, extraia o modelo em português para `.modelos/vosk-model-small-pt-0.3`. Se a transcrição falhar, o nome pode ser preenchido durante a revisão. O aviso é enviado às saídas do Windows configuradas para as câmeras de permanência. [Modelos oficiais do Vosk](https://alphacephei.com/vosk/models.html)

O microfone de rede precisa de um fluxo de áudio no RTSP. As dependências incluem o FFmpeg usado para extrair esse áudio. O campo de alto-falante interno reserva essa saída e desativa o envio ao Windows para aquela câmera. O envio de fala diretamente à Sonoff, a abertura de fechadura e a identificação por voz ainda ficam pendentes. A prévia e o controle PTZ precisam de teste no equipamento e firmware instalados. [Recursos ONVIF e RTSP da Sonoff](https://sonoff.tech/blogs/news/how-to-add-security-camera-to-home-assistant)

Protótipo local para Windows. Exibe o vídeo da webcam, desenha um retângulo verde ao redor de cada rosto frontal detectado e permite cadastrar e reconhecer pessoas pelo rosto.

## Sensibilidade e sensores de presença

Em **Câmeras → Vídeo**, escolha a sensibilidade. Vincule um sensor a cada ambiente com câmeras. As câmeras exibem vídeo quando o sensor está desligado, indisponível ou sem vínculo, e a detecção para atendimento e interação espera uma leitura positiva. Câmeras de saída continuam verificando rostos para encerrar visitas.

Se a câmera Wi-Fi aparecer no eWeLink e ficar sem vídeo no Porteiro, use **Câmeras → Vídeo → Testar vídeo** para ver o diagnóstico. Confira se **ONVIF/RTSP** está habilitado no eWeLink e se a câmera e o PC estão na mesma rede local. A prévia informa quando a porta RTSP está inacessível ou quando ela responde, mas o vídeo não abre. [Configuração da Sonoff CAM-PT2](https://sonoff.tech/en-br/blogs/news/how-to-integrate-sonoff-cam-pt2-into-scrypted)

### Sensor Zigbee Tuya via TinyTuya

O Porteiro se conecta ao hub pela rede local. O identificador Zigbee `node_id` liga cada sensor ao hub. A conta Tuya IoT serve para obter a chave local e o `node_id` pelo assistente do TinyTuya. A leitura durante a operação é feita pelo hub, sem consultas à nuvem. O funcionamento depende do firmware e do suporte do gateway ao protocolo local. [Exemplo oficial do TinyTuya](https://github.com/jasonacox/tinytuya/blob/master/examples/zigbee_gateway.py)

1. Vincule a conta do Smart Life ao projeto Tuya IoT. Na pasta do Porteiro, rode o assistente abaixo. Use o **Access ID**, o **Access Secret**, a região exibida no projeto Tuya e o **Device ID do hub**. O assistente cria `devices.json`, que deve conter a chave do hub e o `node_id` do sensor.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m tinytuya wizard
   ```

2. Configure o hub em `.tuya-presenca.json` uma vez. O app usa os metadados do assistente quando disponíveis. Se precisar informar IP e versão manualmente, use os dados do hub mostrados pelo TinyTuya. O IP pertence ao **hub**, não ao sensor.

   ```json
   {
     "hub": {
       "device_id": "DEVICE_ID_DO_HUB",
       "ip": "",
       "versao": null
     },
     "sensores": {}
   }
   ```

3. Entre como **admin** e abra **Sensores**. Selecione o dispositivo Zigbee, dê um nome a ele e confira o DP e os valores sugeridos pelo app. Clique em **Salvar sensor**. Para sensores com um mapeamento diferente, preencha o DP e os valores conforme o modelo.
4. Clique em **Testar sensor salvo** com o ambiente ocupado e vazio. Confirme que o estado muda entre **Presença detectada** e **Sem presença detectada**.
5. Abra **Ambientes**, escolha o sensor pelo nome no campo **Sensor de presença**, salve o ambiente e use **Stop** e **Play** para aplicar a configuração.

O Porteiro usa apenas o DP de presença para acionar as rotinas. O app deixa de liberar o ambiente se o sensor parar de fornecer um estado válido. Mantenha os arquivos do assistente e das chaves na pasta local ignorada pelo Git. [Assistente e compatibilidade do TinyTuya](https://github.com/jasonacox/tinytuya#setup-wizard---getting-local-keys)

### Sensor via Home Assistant

Para usar um radar Tuya que já esteja no Smart Life, adicione a integração Tuya ao Home Assistant e confirme que o radar expõe uma entidade de presença `binary_sensor.*` cujo estado alterna entre `on` e `off`. A integração depende dos dados que o seu modelo expõe ao Home Assistant. A leitura de luminosidade não participa do acionamento. [Integração Tuya](https://www.home-assistant.io/integrations/tuya)

Crie `.home-assistant.json` na pasta do projeto, usando a URL do seu Home Assistant e um token de longa duração:

```json
{
  "url": "http://homeassistant.local:8123",
  "token": "COLOQUE_SEU_TOKEN_AQUI"
}
```

O arquivo de credenciais é ignorado pelo Git. Depois, abra **Ambientes**, informe a entidade de presença e clique em **Testar sensor**. Vincule a câmera Porteiro ao ambiente **Entrada** e, se quiser, configure o sensor da **Sala** em outro ambiente. Use **Stop** e **Play** para aplicar os vínculos. Com sensor configurado, a entrada exige presença no sensor e confirmação visual para iniciar o atendimento. As falas da sala exigem presença no sensor e uma pessoa reconhecida. Sensor desligado ou indisponível bloqueia novas ações nesse ambiente. [API do Home Assistant](https://developers.home-assistant.io/docs/api/rest/)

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

Em **Modos e frases**, escreva uma frase por linha. Por exemplo, `Olá, {Nome}! Você esteve aqui em {histórico última data} e combinamos que {Nome, Observação}.` Os marcadores aceitam maiúsculas e acentos.

| Marcador | Informação inserida |
| --- | --- |
| `{nome}` | Nome da pessoa |
| `{observação}` ou `{Nome, Observação}` | Observações cadastradas para a pessoa |
| `{histórico}` | Resumo da visita anterior |
| `{histórico última data}`, `{histórico última hora}` | Data ou hora da visita anterior |
| `{histórico interação data}`, `{histórico interação hora}`, `{histórico interação ambiente}`, `{histórico interação câmera}`, `{histórico interação modo}`, `{histórico interação pessoa}`, `{histórico interação frase}` | Coluna correspondente da última fala reproduzida para a pessoa |

### Configurar um perfil para festa ou culto

1. Em **Perfil**, selecione **Festa**, marque `brincadeira_homens` e coloque **30** no campo ao lado. Você pode dar intervalos diferentes aos outros modos.
2. Em **Ambientes**, marque o mesmo modo na **Sala**, com a câmera e o alto-falante vinculados. Em **Pessoas**, atribua o modo a quem pode ouvir essas brincadeiras.
3. Em **Ambientes → Sala**, selecione **Festa** como perfil do ambiente. Na Home, use **Play**. A primeira fala pode entrar na fila assim que uma pessoa elegível é reconhecida. A fila alterna entre as pessoas elegíveis. Para tocar uma frase, o Porteiro exige reconhecimento no mesmo ambiente nos últimos cinco minutos e cancela a fala pendente se a presença deixar de ser válida.
4. Para **Culto**, crie um perfil com os modos de saudação desejados e intervalos maiores. Aplique-o ao ambiente desejado e use **Stop** e **Play**.

O aplicativo sorteia uma frase por modo e ordena a fila pelo horário previsto. Ele usa as alternativas disponíveis antes de repetir uma frase. Ao reconhecer a pessoa na saída, remove as falas pendentes para ela. O atendimento na porta e os avisos aos moradores continuam independentes desse agendamento.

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


## Painel touch no Android

1. Conecte o celular e o PC à mesma rede local. No PowerShell, execute `ipconfig` e anote o **Endereço IPv4 do PC** no adaptador conectado a essa rede.
2. Abra o aplicativo e entre como **admin**. No primeiro acesso, o aplicativo pede que você crie a senha.
3. Abra **Telas Android**, selecione a câmera do tipo **Entrada**, preencha o IPv4 e escolha **Ativar painel**. Copie o link completo, incluindo o trecho depois de `#`.
4. Em **Início**, pressione **Play**. Se já estiver em operação, use **Stop**, espere o status **Parado** e use **Play** de novo.
5. Abra o link completo no Chrome do Android. A imagem aparece quando o sensor da entrada detecta presença e continua por 10 segundos depois de perder a detecção. Com o celular na vertical, a prévia amplia o centro da imagem. Digite um nome e toque em **Enviar**, depois teste **Sim** e **Não**. Para testar o nome digitado, use um rosto que ainda não esteja cadastrado.

O painel usa o navegador e a câmera, o microfone e o alto-falante configurados no PC. O link funciona apenas enquanto a operação estiver rodando. Se o Chrome não abrir a página, confirme o IPv4 do PC e verifique se o Firewall do Windows permite a conexão privada na porta TCP 8765. Use este protótipo HTTP em uma rede local de confiança, pois o tráfego entre celular e PC não é criptografado. Mantenha o link em privado e deixe a porta sem redirecionamento no roteador.

## Permissões no aplicativo

Entre com **nickname e senha**. As contas anteriores mantêm o nickname `admin` ou `usuario` e a senha existente. Pela tela **Administrador**, um administrador pode criar e excluir contas com qualquer um dos dois tipos. Mantenha pelo menos uma conta de administrador.

O usuário comum pode usar **Play** e **Stop**, consultar o **Histórico**, configurar dias, horário e modos de perfis existentes e escolher o perfil e o recebimento de avisos dos ambientes. Somente administradores podem gerenciar cadastros e excluir registros do histórico. A caixa de seleção de cadastros pendentes volta ao número 1 quando a fila fica vazia.

As senhas são armazenadas em SQLite com sal e hash scrypt. Para proteger o banco e a configuração contra acesso direto aos arquivos, use as permissões de pasta do Windows.

## Ambientes Saída e Salão de Festas

Em **Câmeras**, cadastre a câmera da **Saída** com função **Saída** e a câmera do **Salão de Festas** com função **Permanência**. Depois crie cada ambiente, selecione o perfil, vincule sua câmera e informe e teste seu sensor. Para receber avisos da porta no salão, selecione o alto-falante do ambiente e marque a opção de receber avisos. Depois de conferir os novos vínculos e mover qualquer câmera ou alto-falante que ainda precise da **Sala**, exclua a **Sala** pela tela **Ambientes**. Reinicie a operação para aplicar os vínculos.
