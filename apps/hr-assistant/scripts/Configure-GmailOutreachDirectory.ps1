[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$workspace = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$state = Join-Path $workspace 'klink-hr-lovable-20261120/.demo-logs/unified-8890'
$settingsPath = Join-Path $state '.env.gmail-outreach'
$directoryPath = Join-Path $state 'naver-department-directory.json'
$schema = 'klink-hr-outreach-directory-v1'
$project = 'KTCS/KLINK'

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName System.Data

function Write-SetupFile([string] $Path, [string] $Content) {
    $parent = Split-Path -Parent $Path
    [IO.Directory]::CreateDirectory($parent) | Out-Null
    $temporary = Join-Path $parent ('.outreach-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temporary, $Content, [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($temporary, $Path, [NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $Path)
        }
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Set-OutreachPath([string] $Settings, [string] $Key, [string] $Value) {
    $entry = $Key + '="' + $Value.Replace('\', '/') + '"'
    $pattern = '(?m)^' + [Regex]::Escape($Key) + '=[^\r\n]*'
    if ($Settings -match $pattern) {
        return [Regex]::Replace($Settings, $pattern, { $entry })
    }
    return $Settings.TrimEnd() + [Environment]::NewLine + $entry + [Environment]::NewLine
}

function Read-ContactRows([Data.DataTable] $Table) {
    foreach ($row in $Table.Rows) {
        $name = ([string]$row['Name']).Trim()
        $responsibilities = ([string]$row['Responsibilities']).Trim()
        $contactName = ([string]$row['ContactName']).Trim()
        $email = ([string]$row['Email']).Trim()
        $verified = $row['Verified'] -eq $true
        if (-not ($name -or $responsibilities -or $contactName -or $email -or $verified)) { continue }
        if (-not $name -or -not $responsibilities -or $name.Length -gt 80 -or
            $responsibilities.Length -gt 500 -or $contactName.Length -gt 80) {
            throw '부서명과 담당 업무를 확인해 주세요. 부서명·담당자명은 80자, 담당 업무는 500자까지 입력할 수 있습니다.'
        }
        if ($email -and ($email -notmatch '^[a-zA-Z0-9.!#$%&''*+/=?^_{}|~-]{1,64}@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$' -or $email.Length -gt 254)) {
            throw '이메일 주소를 한 칸에 하나씩 입력해 주세요.'
        }
        if ($verified -and (-not $email -or $email -match '\.(invalid|test)$')) {
            throw '주소 확인은 실제 발송에 사용할 이메일을 입력한 줄에서만 선택해 주세요.'
        }
        $id = [string]$row['Id']
        if (-not $id) {
            $id = 'department_' + [Guid]::NewGuid().ToString('N').Substring(0, 20)
            $row['Id'] = $id
        }
        [ordered]@{ id = $id; name = $name; responsibilities = $responsibilities
                    contact_name = $contactName; email = $email; verified = $verified }
    }
}

if (-not (Test-Path -LiteralPath $settingsPath -PathType Leaf)) {
    [Windows.MessageBox]::Show('이 PC에서 8890 Gmail 문의 설정을 찾을 수 없습니다.', '8890 Gmail 담당자 주소록') | Out-Null
    exit 1
}

$rows = [Data.DataTable]::new()
foreach ($column in @('Id', 'Name', 'Responsibilities', 'ContactName', 'Email')) {
    [void]$rows.Columns.Add($column, [string])
}
$verifiedColumn = $rows.Columns.Add('Verified', [bool])
$verifiedColumn.DefaultValue = $false

if (Test-Path -LiteralPath $directoryPath -PathType Leaf) {
    $existing = Get-Content -LiteralPath $directoryPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($existing.schema -ne $schema -or $existing.project -ne $project) {
        [Windows.MessageBox]::Show('기존 주소록 형식을 확인해 주세요. 파일을 변경하지 않았습니다.', '8890 Gmail 담당자 주소록') | Out-Null
        exit 1
    }
    foreach ($entry in $existing.departments) {
        if ($entry.active -eq $false) { continue }
        [void]$rows.Rows.Add([string]$entry.id, [string]$entry.name, [string]$entry.responsibilities,
                            [string]$entry.contact_name, [string]$entry.email, [bool]$entry.verified)
    }
} else {
    [void]$rows.Rows.Add('hr_operations', '인사 운영', '채용·발령·근태·휴가·급여·복지', '', '', $false)
    [void]$rows.Rows.Add('forms', '증명서·양식', '증명서 발급과 업무 양식', '', '', $false)
    [void]$rows.Rows.Add('ai_quality', 'AI 답변·근거', 'AI 답변과 인용 근거 확인', '', '', $false)
    [void]$rows.Rows.Add('service', '서비스 지원', '접속·계정과 서비스 이용', '', '', $false)
}
$rows.add_ColumnChanged({
    param($sourceTable, $change)
    if ($change.Column.ColumnName -eq 'Email' -and $change.Row['Verified'] -eq $true) {
        $change.Row['Verified'] = $false
    }
})

[xml]$layout = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="8890 Gmail 담당자 주소록" Width="960" Height="460"
        MinWidth="720" MinHeight="380" WindowStartupLocation="CenterScreen"
        FontFamily="Malgun Gothic" FontSize="14">
    <Grid Margin="22">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>
        <StackPanel>
            <TextBlock Text="8890 Gmail 담당자 주소록" FontSize="24" FontWeight="SemiBold"/>
            <TextBlock Text="발신 계정은 8890에 연결된 Gmail을 사용합니다." Margin="0,7,0,15"/>
        </StackPanel>
        <StackPanel Grid.Row="1" Margin="0,0,0,6">
            <TextBlock Text="실제 수신 주소를 확인한 줄에만 주소 확인을 선택하세요. 표 맨 아래에 부서를 추가할 수 있습니다."
                       TextWrapping="Wrap" Margin="0,4,0,1"/>
        </StackPanel>
        <DataGrid x:Name="Contacts" Grid.Row="2" AutoGenerateColumns="False" CanUserAddRows="True"
                  CanUserDeleteRows="True" SelectionUnit="FullRow" HeadersVisibility="Column"
                  RowHeight="34" FontSize="13">
            <DataGrid.Columns>
                <DataGridTextColumn Header="부서명" Binding="{Binding Name}" Width="115"/>
                <DataGridTextColumn Header="담당 업무" Binding="{Binding Responsibilities}" Width="2*"/>
                <DataGridTextColumn Header="담당자명" Binding="{Binding ContactName}" Width="105"/>
                <DataGridTextColumn Header="이메일" Binding="{Binding Email}" Width="2*"/>
                <DataGridCheckBoxColumn Header="주소 확인" Binding="{Binding Verified, UpdateSourceTrigger=PropertyChanged}" Width="84"/>
            </DataGrid.Columns>
        </DataGrid>
        <DockPanel Grid.Row="3" Margin="0,13,0,0" LastChildFill="True">
            <StackPanel DockPanel.Dock="Right" Orientation="Horizontal">
                <Button x:Name="SaveSetup" Content="주소록 저장" Width="105" Height="34" Margin="10,0,8,0"/>
                <Button x:Name="CloseSetup" Content="닫기" Width="74" Height="34" IsCancel="True"/>
            </StackPanel>
            <TextBlock x:Name="Status" TextWrapping="Wrap" VerticalAlignment="Center"
                       Text="저장 후 8890 인사담당자 계정에서 문의마다 최종 승인하고 발송하세요."/>
        </DockPanel>
    </Grid>
</Window>
'@

$xmlReader = [Xml.XmlNodeReader]::new($layout)
$window = [Windows.Markup.XamlReader]::Load($xmlReader)
$grid = $window.FindName('Contacts')
$status = $window.FindName('Status')
$grid.ItemsSource = $rows.DefaultView

$window.FindName('SaveSetup').Add_Click({
    [void]$grid.CommitEdit([Windows.Controls.DataGridEditingUnit]::Cell, $true)
    [void]$grid.CommitEdit([Windows.Controls.DataGridEditingUnit]::Row, $true)
    try {
        $contacts = @(Read-ContactRows $rows)
        if ($contacts.Count -gt 30) { throw '부서는 30개까지 등록할 수 있습니다.' }
    } catch {
        $status.Text = $_.Exception.Message
        return
    }

    try {
        $settings = [IO.File]::ReadAllText($settingsPath)
        $directoryValue = if ($contacts.Count) { $directoryPath } else { '' }
        $settings = Set-OutreachPath $settings 'KLINK_GMAIL_OUTREACH_DIRECTORY' $directoryValue
        $hasVerified = @($contacts | Where-Object verified).Count -gt 0
        $book = [ordered]@{schema=$schema; project=$project; source='8890 부서 담당자 설정'
            synthetic=(-not $hasVerified); departments=$contacts }
        Write-SetupFile $directoryPath ($book | ConvertTo-Json -Depth 5)
        Write-SetupFile $settingsPath $settings
        $status.Text = if ($hasVerified) {
            '주소록을 저장했습니다. 8890에서 수신 주소와 메일 내용을 확인하고 최종 승인하세요.'
        } else {
            '주소록을 저장했습니다. 발송하려면 확인된 담당자 이메일이 한 곳 이상 필요합니다.'
        }
    } catch {
        $status.Text = '주소록을 저장하지 못했습니다. 다시 저장해 주세요.'
    }
})
$window.FindName('CloseSetup').Add_Click({ $window.Close() })
[void]$window.ShowDialog()
