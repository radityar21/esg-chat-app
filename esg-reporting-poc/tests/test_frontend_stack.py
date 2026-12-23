"""EsgFrontendStack: Amplify app, branch, VITE_* variables and the custom domain as code (see infra/stacks/frontend_stack.py)."""
import sys
from pathlib import Path

import pytest

pytest.importorskip("aws_cdk")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infra"))

import aws_cdk as cdk  # noqa: E402
from aws_cdk.assertions import Match, Template  # noqa: E402
from stacks.frontend_stack import EsgFrontendStack  # noqa: E402


def _template(domain="esg.tmi.tokaicom-mitra.co.id"):
    app = cdk.App()
    st = EsgFrontendStack(app, "EsgFrontendStack", env=cdk.Environment(account="061039769766", region="us-east-1"),
                          repository="https://github.com/radityar21/esg-chat-app", branch="main-agentcore", domain_name=domain,
                          api_url="https://api.example", cognito_client_id="client-id", cognito_domain_url="https://esg.auth.us-east-1.amazoncognito.com")
    return Template.from_stack(st)


def test_app_has_the_three_frontend_variables_and_a_secret_token():
    t = _template()
    t.has_resource_properties("AWS::Amplify::App", {
        "Name": "esg-intelligence", "Platform": "WEB", "Repository": "https://github.com/radityar21/esg-chat-app",
        "AccessToken": "{{resolve:secretsmanager:esg/amplify-github-token:SecretString:::}}",  # a reference, never the token itself
        "EnvironmentVariables": Match.array_with([{"Name": "VITE_PLATFORM_API_URL", "Value": "https://api.example"},
                                                  {"Name": "VITE_COGNITO_DOMAIN", "Value": "https://esg.auth.us-east-1.amazoncognito.com"},
                                                  {"Name": "VITE_COGNITO_CLIENT_ID", "Value": "client-id"}]),
        "CustomRules": [Match.object_like({"Target": "/index.html", "Status": "200"})],
    })


def test_branch_builds_automatically():
    _template().has_resource_properties("AWS::Amplify::Branch", {"BranchName": "main-agentcore", "Stage": "PRODUCTION", "EnableAutoBuild": True})


def test_domain_serves_root_and_www():
    _template().has_resource_properties("AWS::Amplify::Domain", {
        "DomainName": "esg.tmi.tokaicom-mitra.co.id", "EnableAutoSubDomain": False,
        "SubDomainSettings": [{"BranchName": "main-agentcore", "Prefix": ""}, {"BranchName": "main-agentcore", "Prefix": "www"}]})


def test_without_a_domain_there_is_no_domain_resource():
    _template(domain=None).resource_count_is("AWS::Amplify::Domain", 0)
